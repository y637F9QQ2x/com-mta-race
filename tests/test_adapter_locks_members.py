"""Adapter behaviour for lock modes, lock wrappers, nested members, addresses and grouping."""

from __future__ import annotations

import binaryninja as bn
import pytest
from ilbuild import Coclass

from com_mta_race import bn_adapter as adapter
from com_mta_race.core.model import OP_LOAD, OP_STORE


def _members(co, func):
    _, identity = adapter.coclass_of(func)
    return adapter.method_members(co.bv, func, identity)[0]


def _guarded_store(acquire, release=None):
    """A method that writes this->field (offset 8) between ``acquire`` and ``release`` calls."""
    co = Coclass("CSample")
    func, this, h = co.method("Guarded")
    co.lock(acquire, 0x9000)
    body = [h.call(h.const_ptr(0x9000)), h.assign(h.deref_field(h.var(this), 8), h.const(1))]
    if release is not None:
        co.lock(release, 0x9008)
        body.append(h.call(h.const_ptr(0x9008)))
    h.install(body)
    return co, func


def _store(members):
    return next(m for m in members if m["op"] == OP_STORE)


# ------------------------------------------------------------- lock modes


def test_a_shared_srw_acquisition_does_not_protect_a_write():
    co, func = _guarded_store("AcquireSRWLockShared", "ReleaseSRWLockShared")
    store = _store(_members(co, func))
    assert store["dominated_by_lock"] is True and store["lock"] == "AcquireSRWLockShared"
    report = adapter.analyze_view(co.bv, "Both")[0]
    assert any(pair.offset == 8 for pair in report.pairs)


def test_an_exclusive_srw_acquisition_protects_a_write():
    co, func = _guarded_store("AcquireSRWLockExclusive", "ReleaseSRWLockExclusive")
    assert _store(_members(co, func))["lock"] == "AcquireSRWLockExclusive"
    assert adapter.analyze_view(co.bv, "Both")[0].pairs == ()


def test_an_outer_exclusive_lock_keeps_a_nested_shared_section_protected():
    co = Coclass("CSample")
    func, this, h = co.method("Nested")
    co.lock("EnterCriticalSection", 0x9000)
    co.lock("AcquireSRWLockShared", 0x9010)
    h.install([
        h.call(h.const_ptr(0x9000)),
        h.call(h.const_ptr(0x9010)),
        h.assign(h.deref_field(h.var(this), 8), h.const(1)),
    ])
    assert _store(_members(co, func))["lock"] == "EnterCriticalSection"
    assert adapter.analyze_view(co.bv, "Both")[0].pairs == ()


def test_try_enter_still_counts_as_an_acquisition():
    co, func = _guarded_store("TryEnterCriticalSection")
    assert adapter.analyze_view(co.bv, "Both")[0].pairs == ()


def test_a_store_after_the_release_is_unprotected():
    co = Coclass("CSample")
    func, this, h = co.method("AfterRelease")
    co.lock("EnterCriticalSection", 0x9000)
    co.lock("LeaveCriticalSection", 0x9008)
    h.install([
        h.call(h.const_ptr(0x9000)),
        h.call(h.const_ptr(0x9008)),
        h.call(h.const_ptr(0x9008)),  # an unbalanced extra release is ignored
        h.assign(h.deref_field(h.var(this), 8), h.const(1)),
    ])
    store = _store(_members(co, func))
    assert store["dominated_by_lock"] is False and "lock" not in store


# ------------------------------------------------------------- lock wrappers


@pytest.mark.parametrize("acquire, release", [
    ("CComCriticalSection::Lock", "CComCriticalSection::Unlock"),
    ("ATL::CComAutoCriticalSection::Lock", "ATL::CComAutoCriticalSection::Unlock"),
    ("CComSafeDeleteCriticalSection::Lock", "CComSafeDeleteCriticalSection::Unlock"),
    ("ATL::CComObjectRootEx<class ATL::CComMultiThreadModel>::Lock",
     "ATL::CComObjectRootEx<class ATL::CComMultiThreadModel>::Unlock"),
    ("__imp__Mtx_lock", "__imp__Mtx_unlock"),
    ("std::mutex::lock", "std::mutex::unlock"),
])
def test_recognised_lock_wrappers_protect_a_write(acquire, release):
    co, func = _guarded_store(acquire, release)
    store = _store(_members(co, func))
    assert store["dominated_by_lock"] is True
    assert store["lock"] in ("EnterCriticalSection", "AcquireSRWLockExclusive")
    assert adapter.analyze_view(co.bv, "Both")[0].pairs == ()


@pytest.mark.parametrize("name", [
    "ATL::CComObjectRootEx<class ATL::CComSingleThreadModel>::Lock",  # a no-op lock
    "CComObjectRootEx<CComMultiThreadModelNoCS>::Lock",  # a no-op lock
    "CFoo::Lock",  # an unknown class
])
def test_other_lock_named_methods_do_not_protect(name):
    co, func = _guarded_store(name)
    store = _store(_members(co, func))
    assert store["dominated_by_lock"] is False
    assert any(pair.offset == 8 for pair in adapter.analyze_view(co.bv, "Both")[0].pairs)


def test_a_wrapper_release_pops_the_lock():
    co = Coclass("CSample")
    func, this, h = co.method("M")
    co.lock("CComCriticalSection::Lock", 0x9000)
    co.lock("CComCriticalSection::Unlock", 0x9008)
    h.install([
        h.call(h.const_ptr(0x9000)),
        h.call(h.const_ptr(0x9008)),
        h.assign(h.deref_field(h.var(this), 8), h.const(1)),
    ])
    assert _store(_members(co, func))["dominated_by_lock"] is False


def test_lock_call_of_an_empty_name():
    assert adapter._lock_call("") == ("", "")
    assert adapter._lock_call(None) == ("", "")
    assert adapter._lock_call("InterlockedIncrement") == ("atomic", "")
    assert adapter._lock_call("strlen") == ("", "")


# ------------------------------------------------------------- nested members


def test_a_store_to_an_embedded_struct_member_is_one_store_at_the_summed_offset():
    co = Coclass("CSample")
    func, this, h = co.method("SetInner")
    h.install([h.assign(h.struct_field(h.deref_field(h.var(this), 0x10), 4), h.const(1))])
    assert [(m["offset"], m["op"]) for m in _members(co, func)] == [(0x14, OP_STORE)]


def test_embedded_sub_fields_stay_apart():
    co = Coclass("CSample", threading="Both")
    func, this, h = co.method("WriteA")
    h.install([h.assign(h.struct_field(h.deref_field(h.var(this), 0x10), 0), h.const(1))])
    func2, this2, h2 = co.method("ReadB")
    h2.install([h2.assign(h2.deref_field(h2.var(this2), 0x40), h2.struct_field(h2.deref_field(h2.var(this2), 0x10), 8))])
    report = adapter.analyze_view(co.bv, "Both")[0]
    cross = [pair for pair in report.pairs if not pair.reflexive]
    assert not any({pair.method_a, pair.method_b} == {"WriteA", "ReadB"} for pair in cross)
    assert {(m["offset"], m["op"]) for m in _members(co, func2)} == {(0x18, OP_LOAD), (0x40, OP_STORE)}


def test_doubly_nested_struct_members_sum_every_offset():
    co = Coclass("CSample")
    func, this, h = co.method("Deep")
    inner = h.struct_field(h.struct_field(h.deref_field(h.var(this), 0x10), 0x8), 0x2)
    h.install([h.assign(inner, h.const(1))])
    assert [(m["offset"], m["op"]) for m in _members(co, func)] == [(0x1A, OP_STORE)]


def test_a_constant_index_into_an_embedded_array_is_a_store_at_the_element():
    co = Coclass("CSample")
    func, this, h = co.method("SetSlot")
    array = h.typed(h.deref_field(h.var(this), 0x20), bn.Type(bn.TypeClass.ArrayTypeClass, 16, "int32_t[4]"))
    h.install([h.assign(h.array_index(array, h.const(2), size=4), h.const(1))])
    assert [(m["offset"], m["op"]) for m in _members(co, func)] == [(0x28, OP_STORE)]


@pytest.mark.parametrize("member_type", [None, bn.Type(bn.TypeClass.PointerTypeClass, 8, "int32_t*")])
def test_indexing_through_a_pointer_member_is_a_load_of_the_pointer(member_type):
    co = Coclass("CSample")
    func, this, h = co.method("ViaPointer")
    pointer = h.deref_field(h.var(this), 0x20)
    if member_type is not None:
        h.typed(pointer, member_type)
    h.install([h.assign(h.array_index(pointer, h.const(2), size=4), h.const(1))])
    assert [(m["offset"], m["op"]) for m in _members(co, func)] == [(0x20, OP_LOAD)]


def test_a_non_constant_index_into_an_embedded_array_keeps_the_member_load():
    co = Coclass("CSample")
    func, this, h = co.method("SetAny")
    other = func.add_variable("i", bn.Type.int(8))
    array = h.typed(h.deref_field(h.var(this), 0x20), bn.Type(bn.TypeClass.ArrayTypeClass, 16, "int32_t[4]"))
    h.install([h.assign(h.array_index(array, h.var(other), size=4), h.const(1))])
    assert [(m["offset"], m["op"]) for m in _members(co, func)] == [(0x20, OP_LOAD)]


def test_a_member_reached_through_a_pointer_member_is_not_followed():
    co = Coclass("CSample")
    func, this, h = co.method("Chase")
    h.install([h.assign(h.deref_field(h.deref_field(h.var(this), 8), 4), h.const(1))])
    assert [(m["offset"], m["op"]) for m in _members(co, func)] == [(8, OP_LOAD)]


def test_a_struct_field_of_an_unrelated_value_is_ignored():
    co = Coclass("CSample")
    func, this, h = co.method("Other")
    other = func.add_variable("o", bn.Type.int(8))
    h.install([h.assign(h.struct_field(h.deref_field(h.var(other), 8), 4), h.const(1))])
    assert _members(co, func) == []


def test_the_address_of_a_nested_member_is_not_a_load_and_is_atomic_under_interlocked():
    co = Coclass("CSample")
    func, this, h = co.method("AtomicInner")
    co.lock("InterlockedIncrement", 0x9100)
    co.lock("memset", 0x9110)
    h.install([
        h.call(h.const_ptr(0x9110), [h.address_of(h.struct_field(h.deref_field(h.var(this), 0x40), 4))]),
        h.call(h.const_ptr(0x9100), [h.address_of(h.struct_field(h.deref_field(h.var(this), 0x10), 4))]),
    ])
    assert [(m["offset"], m["op"], m["atomic"]) for m in _members(co, func)] == [(0x14, OP_STORE, True)]


def test_nested_member_depth_is_bounded(monkeypatch):
    monkeypatch.setattr(adapter, "_MAX_MEMBER_DEPTH", 1)
    co = Coclass("CSample")
    func, this, h = co.method("Deep")
    inner = h.struct_field(h.struct_field(h.deref_field(h.var(this), 0x10), 0x8), 0x2)
    h.install([h.assign(inner, h.const(1))])
    members = _members(co, func)
    assert (0x1A, OP_STORE) not in {(m["offset"], m["op"]) for m in members}


def test_a_nested_offset_beyond_the_limit_is_ignored(monkeypatch):
    monkeypatch.setattr(adapter, "MAX_OFFSET", 0x11)
    co = Coclass("CSample")
    func, this, h = co.method("Far")
    array = h.typed(h.deref_field(h.var(this), 0x10), bn.Type(bn.TypeClass.ArrayTypeClass, 16, "int32_t[4]"))
    h.install([
        h.assign(h.struct_field(h.deref_field(h.var(this), 0x10), 4), h.const(1)),
        h.assign(h.array_index(array, h.const(1), size=4), h.const(1)),
    ])
    assert OP_STORE not in {m["op"] for m in _members(co, func)}


# ------------------------------------------------------------- addresses


def test_access_addresses_are_recorded_and_reach_the_report():
    co = Coclass("CSample", threading="Both")
    func, this, h = co.method("Increment")
    h.address = 0x401234
    h.install([h.assign(h.deref_field(h.var(this), 8), h.add(h.deref_field(h.var(this), 8), h.const(1)))])
    members = _members(co, func)
    assert {m["address"] for m in members} == {0x401234}
    report = adapter.analyze_view(co.bv, "Both")[0]
    assert report.pairs and all(pair.address == 0x401234 for pair in report.pairs)
    assert report.rows()[0]["address"] == 0x401234
    assert "`0x401234`" in report.markdown()


def test_an_unknown_address_is_not_recorded():
    co = Coclass("CSample")
    func, this, h = co.method("M")
    h.install([h.assign(h.deref_field(h.var(this), 8), h.const(1))])
    assert "address" not in _members(co, func)[0]


# ------------------------------------------------------------- grouping


def _untyped_method(co, name, type_text="void*"):
    return co.method(name, this_type=bn.Type(bn.TypeClass.PointerTypeClass, 8, type_text))


def test_untyped_methods_are_grouped_by_the_symbol_class():
    co = Coclass("Unused")
    for name, type_text in (("CFoo::Inc", "void*"), ("CBar::Inc", "int64_t*"), ("CFoo::Reset", "void const*")):
        func, this, h = _untyped_method(co, name, type_text)
        h.install([h.assign(h.deref(h.add(h.var(this), h.const(8))), h.const(1))])
    reports = adapter.analyze_view(co.bv, "Both")
    assert sorted((r.coclass, r.method_count) for r in reports) == [("CBar", 1), ("CFoo", 2)]


def test_the_symbol_class_comes_from_the_demangled_short_name():
    co = Coclass("Unused")
    func, this, h = _untyped_method(co, "?Inc@CFoo@@QEAAXXZ")
    func.short_name = "ATL::CComObject<CFoo>::Inc"
    h.install([h.assign(h.deref(h.var(this)), h.const(1))])
    assert adapter.coclass_of(func)[0] == "ATL::CComObject<CFoo>"


def test_a_typed_this_ignores_the_symbol_class():
    co = Coclass("CTyped")
    func, this, h = co.method("COther::Method")
    assert adapter.coclass_of(func)[0] == "CTyped"


def test_an_untyped_this_without_a_qualified_name_keeps_the_type_name():
    co = Coclass("Unused")
    func, this, h = _untyped_method(co, "sub_401000", "uint64_t*")
    assert adapter.coclass_of(func)[0] == "uint64_t"


def test_the_function_command_uses_the_same_symbol_grouping():
    from com_mta_race import plugin

    bn.set_ui_enabled(False)
    co = Coclass("Unused")
    func, this, h = _untyped_method(co, "CFoo::Inc")
    h.install([h.assign(h.deref(h.var(this)), h.const(1))])
    other, other_this, h2 = _untyped_method(co, "CBar::Inc")
    h2.install([h2.assign(h2.deref(h2.var(other_this)), h2.const(1))])
    reports = plugin.cmd_scan_function(co.bv, func)
    assert [r.coclass for r in reports] == ["CFoo"]


@pytest.mark.parametrize("name, expected", [
    ("CFoo::Method", "CFoo"),
    ("ns::CFoo::Method", "ns::CFoo"),
    ("ATL::CComObject<ns::CFoo>::AddRef", "ATL::CComObject<ns::CFoo>"),
    ("CFoo::Method(int, std::string)", "CFoo"),
    ("Method", ""),
    ("::Method", ""),
    ("helper(a::b)", ""),
    ("A<B>>::C", "A<B>>"),
    ("", ""),
])
def test_class_qualifier(name, expected):
    assert adapter._class_qualifier(name) == expected


# ------------------------------------------------------------- IL form


def test_the_plain_hlil_is_walked_without_generating_ssa():
    co = Coclass("CSample")
    func, this, h = co.method("M")
    hlil = h.install([h.assign(h.deref_field(h.var(this), 8), h.const(1))])
    hlil.ssa_error = AssertionError("SSA form must not be generated")
    assert [(m["offset"], m["op"]) for m in _members(co, func)] == [(8, OP_STORE)]


def test_ssa_is_a_fallback_when_the_plain_form_is_empty():
    co = Coclass("CSample")
    func, this, h = co.method("M")
    ssa = h.install([h.assign(h.deref_field(h.var_ssa(this, 1), 8), h.const(1))])
    empty = bn.FakeHLILFunction(func, None, [])
    empty._ssa = ssa
    func.set_hlil(empty)
    assert [(m["offset"], m["op"]) for m in _members(co, func)] == [(8, OP_STORE)]


# ------------------------------------------------------------- caps and notes


def test_functions_beyond_the_scan_cap_are_noted(monkeypatch):
    monkeypatch.setattr(adapter, "MAX_FUNCTIONS", 1)
    co = Coclass("CSample", threading="Both")
    for name in ("A", "B"):
        func, this, h = co.method(name)
        h.install([h.assign(h.deref_field(h.var(this), 8), h.const(1))])
    reports = adapter.analyze_view(co.bv, "Both")
    assert reports and any("scanned 1 of at least 2 functions" in w for w in reports[0].warnings)
    assert bn.logs("warn", "scanned 1 of at least 2 functions")


def test_the_node_cap_note_names_the_node_cap(monkeypatch):
    monkeypatch.setattr(adapter, "MAX_NODES_PER_METHOD", 3)
    co = Coclass("CSample", threading="Both")
    func, this, h = co.method("Big")
    h.install([h.assign(h.deref_field(h.var(this), 8), h.const(1)), h.assign(h.deref_field(h.var(this), 16), h.const(1))])
    warnings = adapter.analyze_view(co.bv, "Both")[0].warnings
    assert any("IL walk capped at 3 nodes" in w for w in warnings)
    assert not any("member accesses capped" in w for w in warnings)


def test_the_member_cap_note_names_the_member_cap(monkeypatch):
    monkeypatch.setattr(adapter, "MAX_MEMBERS_PER_METHOD", 1)
    co = Coclass("CSample", threading="Both")
    func, this, h = co.method("Big")
    h.install([h.assign(h.deref_field(h.var(this), 8), h.const(1)), h.assign(h.deref_field(h.var(this), 16), h.const(1))])
    warnings = adapter.analyze_view(co.bv, "Both")[0].warnings
    assert any("member accesses capped at 1" in w for w in warnings)
