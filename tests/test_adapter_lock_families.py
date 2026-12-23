"""Adapter regressions: custom lock wrappers, release matching by lock family, and type/name parsing."""

from __future__ import annotations

import binaryninja as bn
import pytest
from ilbuild import Coclass

from com_mta_race import bn_adapter as adapter
from com_mta_race.core.model import OP_STORE


def _members(co, func):
    _, identity = adapter.coclass_of(func)
    return adapter.method_members(co.bv, func, identity)[0]


def _store(members):
    return next(m for m in members if m["op"] == OP_STORE)


def _sequence(names):
    """A method that calls each of ``names`` in order, then writes this->field (offset 8)."""
    co = Coclass("CSample")
    func, this, h = co.method("M")
    body = []
    for index, name in enumerate(names):
        addr = 0x9000 + index * 0x10
        co.lock(name, addr)
        body.append(h.call(h.const_ptr(addr)))
    body.append(h.assign(h.deref_field(h.var(this), 8), h.const(1)))
    h.install(body)
    return co, func


def _racy(co):
    return any(pair.offset == 8 for pair in adapter.analyze_view(co.bv, "Both")[0].pairs)


# ------------------------------------------------------------- custom wrappers


@pytest.mark.parametrize("acquire, release", [
    ("CCriticalSection::Enter", "CCriticalSection::Leave"),
    ("CSRWLock::AcquireExclusive", "CSRWLock::ReleaseExclusive"),
    ("CAutoCriticalSection::Enter", None),
])
def test_custom_exclusive_wrappers_protect_a_write(acquire, release):
    # Regression: the walk recorded the wrapper's own name as the lock, which the
    # core does not accept as an acquiring call, so the write was reported racing.
    co, func = _sequence([acquire])
    store = _store(_members(co, func))
    assert store["dominated_by_lock"] is True and "lock" not in store
    assert not _racy(co)
    if release is not None:
        co, func = _sequence([acquire, release])
        assert _store(_members(co, func))["dominated_by_lock"] is False


def test_a_custom_shared_srw_wrapper_does_not_protect_a_write():
    co, func = _sequence(["CSRWLock::AcquireShared"])
    store = _store(_members(co, func))
    assert store["dominated_by_lock"] is True and store["lock"] == "CSRWLock::AcquireShared"
    assert _racy(co)


def test_lock_call_names_only_recognised_exclusive_or_shared_acquires():
    assert adapter._lock_call("CCriticalSection::Enter") == ("acquire", "")
    assert adapter._lock_call("CSRWLock::AcquireExclusive") == ("acquire", "")
    assert adapter._lock_call("EnterCriticalSection") == ("acquire", "EnterCriticalSection")
    assert adapter._lock_call("AcquireSRWLockShared") == ("acquire", "AcquireSRWLockShared")
    assert adapter._lock_call("LeaveCriticalSection") == ("release", "LeaveCriticalSection")


def test_an_outer_custom_exclusive_wrapper_keeps_a_nested_shared_section_protected():
    co, func = _sequence(["CCriticalSection::Enter", "AcquireSRWLockShared"])
    store = _store(_members(co, func))
    assert store["dominated_by_lock"] is True and "lock" not in store
    assert not _racy(co)


# ------------------------------------------------------------- release matching


def test_releasing_the_outer_exclusive_lock_leaves_only_the_shared_one():
    # Regression: the release popped the innermost (shared) entry, so the write
    # looked protected by the critical section that had already been left.
    co, func = _sequence(["EnterCriticalSection", "AcquireSRWLockShared", "LeaveCriticalSection"])
    assert _store(_members(co, func))["lock"] == "AcquireSRWLockShared"
    assert _racy(co)


def test_releasing_the_outer_shared_lock_keeps_the_exclusive_one():
    # Regression: the release popped the innermost (exclusive) entry, a false positive.
    co, func = _sequence(["AcquireSRWLockShared", "EnterCriticalSection", "ReleaseSRWLockShared"])
    assert _store(_members(co, func))["lock"] == "EnterCriticalSection"
    assert not _racy(co)


def test_an_exclusive_srw_release_matches_the_exclusive_srw_acquire():
    co, func = _sequence(["AcquireSRWLockExclusive", "AcquireSRWLockShared", "ReleaseSRWLockExclusive"])
    assert _store(_members(co, func))["lock"] == "AcquireSRWLockShared"
    co, func = _sequence(["std::mutex::lock", "AcquireSRWLockShared", "std::mutex::unlock"])
    assert _store(_members(co, func))["lock"] == "AcquireSRWLockShared"


def test_a_wrapper_unlock_matches_its_critical_section():
    co, func = _sequence(["CComCriticalSection::Lock", "AcquireSRWLockShared", "CComCriticalSection::Unlock"])
    assert _store(_members(co, func))["lock"] == "AcquireSRWLockShared"


def test_a_release_without_a_matching_family_pops_the_innermost_lock():
    co, func = _sequence(["EnterCriticalSection", "ReleaseSRWLockExclusive"])
    store = _store(_members(co, func))
    assert store["dominated_by_lock"] is False and "lock" not in store


def test_lock_family():
    assert adapter._lock_family("EnterCriticalSection") == "critical_section"
    assert adapter._lock_family("CComCriticalSection::Unlock") == "critical_section"
    assert adapter._lock_family("AcquireSRWLockShared") == "srw_shared"
    assert adapter._lock_family("ReleaseSRWLockShared") == "srw_shared"
    assert adapter._lock_family("_Mtx_unlock") == "srw_exclusive"
    assert adapter._lock_family("ReleaseSRWLockExclusive") == "srw_exclusive"
    assert adapter._lock_family("strlen") == ""


# ------------------------------------------------------------- type and name parsing


@pytest.mark.parametrize("text", ["void* const", "void * const *", "char const*", "const void*", "int64_t* volatile"])
def test_qualified_untyped_pointers_are_untyped(text):
    assert adapter._is_untyped(text) is True


@pytest.mark.parametrize("text", ["CFoo*", "struct CFoo* const", "class CFoo const*"])
def test_class_pointers_are_typed(text):
    assert adapter._is_untyped(text) is False


def test_a_const_void_this_is_grouped_by_the_symbol_class():
    co = Coclass("Unused")
    func, this, h = co.method("CFoo::Inc", this_type=bn.Type(bn.TypeClass.PointerTypeClass, 8, "void* const"))
    assert adapter.coclass_of(func)[0] == "CFoo"


@pytest.mark.parametrize("name, expected", [
    ("void __cdecl CFoo::Bar(void)", "CFoo"),
    ("public: virtual long __stdcall ns::CFoo::QueryInterface(struct _GUID const &, void **)", "ns::CFoo"),
    ("int32_t ATL::CComObject<class CFoo>::AddRef()", "ATL::CComObject<class CFoo>"),
    ("ATL::CComObject<class CFoo>::AddRef", "ATL::CComObject<class CFoo>"),
])
def test_class_qualifier_drops_the_return_type_and_calling_convention(name, expected):
    assert adapter._class_qualifier(name) == expected


@pytest.mark.parametrize("name, expected", [
    ("`anonymous namespace'::CFoo::Bar", "`anonymous namespace'::CFoo"),
    ("void __cdecl `anonymous namespace'::CFoo::Bar(void)", "`anonymous namespace'::CFoo"),
    ("ns::`anonymous namespace'::CFoo::Bar", "ns::`anonymous namespace'::CFoo"),
    ("ATL::CComObject<class `anonymous namespace'::CFoo>::AddRef", "ATL::CComObject<class `anonymous namespace'::CFoo>"),
])
def test_class_qualifier_keeps_an_msvc_quoted_scope_whole(name, expected):
    assert adapter._class_qualifier(name) == expected


def test_an_anonymous_namespace_void_this_is_grouped_by_the_full_symbol_class():
    co = Coclass("Unused")
    func, this, h = co.method("`anonymous namespace'::CFoo::Inc", this_type=bn.Type(bn.TypeClass.PointerTypeClass, 8, "void*"))
    assert adapter.coclass_of(func)[0] == "`anonymous namespace'::CFoo"
