from __future__ import annotations

import pytest

from com_mta_race.core.apartment import classify_threading_model
from com_mta_race.core import pairs as pairs_module
from com_mta_race.core.model import OP_LOAD, OP_STORE, Coclass, MemberAccess, Method
from com_mta_race.core.pairs import SEVERITY_HIGH, SEVERITY_MEDIUM, rank_pairs

CONCURRENT = classify_threading_model("Both")
SERIAL = classify_threading_model("Apartment")


def _coclass(*methods):
    return Coclass("CFoo", "Both", tuple(methods))


def _m(name, *accesses):
    return Method(name, tuple(accesses))


def test_serialised_apartment_yields_no_pairs():
    coclass = _coclass(_m("A", MemberAccess(8, OP_STORE, seq=0)))
    assert rank_pairs(coclass, SERIAL).pairs == ()


def test_two_unprotected_writers_write_write():
    a = _m("A", MemberAccess(8, OP_LOAD, seq=0), MemberAccess(8, OP_STORE, seq=1))
    b = _m("B", MemberAccess(8, OP_LOAD, seq=0), MemberAccess(8, OP_STORE, seq=1))
    ranked = rank_pairs(_coclass(a, b), CONCURRENT)
    keys = [(p.method_a, p.method_b, p.reflexive) for p in ranked.pairs]
    assert keys == [("A", "A", True), ("A", "B", False), ("B", "B", True)]
    assert all(p.severity == SEVERITY_HIGH and p.access_kind == "write-write" for p in ranked.pairs)
    assert ranked.pairs[1].rmw is True


def test_writer_versus_reader_is_read_write_medium():
    a = _m("A", MemberAccess(8, OP_STORE, seq=0))
    b = _m("B", MemberAccess(8, OP_LOAD, seq=0))
    ranked = rank_pairs(_coclass(a, b), CONCURRENT)
    assert [(p.method_a, p.method_b, p.reflexive, p.severity, p.access_kind) for p in ranked.pairs] == [
        ("A", "A", True, SEVERITY_HIGH, "write-write"),
        ("A", "B", False, SEVERITY_MEDIUM, "read-write"),
    ]


def test_rmw_writer_against_reader_is_high():
    a = _m("A", MemberAccess(8, OP_LOAD, seq=0), MemberAccess(8, OP_STORE, seq=1))
    b = _m("B", MemberAccess(8, OP_LOAD, seq=0))
    ranked = rank_pairs(_coclass(a, b), CONCURRENT)
    pair = next(p for p in ranked.pairs if not p.reflexive)
    assert pair.access_kind == "read-write" and pair.rmw is True and pair.severity == SEVERITY_HIGH


def test_no_unprotected_writer_yields_no_pairs():
    a = _m("A", MemberAccess(8, OP_STORE, seq=0, dominated_by_lock=True))
    b = _m("B", MemberAccess(8, OP_LOAD, seq=0))
    assert rank_pairs(_coclass(a, b), CONCURRENT).pairs == ()


def test_atomic_writer_does_not_race_with_reader_alone():
    a = _m("A", MemberAccess(8, OP_STORE, seq=0, atomic=True))
    b = _m("B", MemberAccess(8, OP_LOAD, seq=0))
    assert rank_pairs(_coclass(a, b), CONCURRENT).pairs == ()


def test_different_offsets_do_not_pair():
    a = _m("A", MemberAccess(8, OP_STORE, seq=0))
    b = _m("B", MemberAccess(16, OP_STORE, seq=0))
    ranked = rank_pairs(_coclass(a, b), CONCURRENT)
    assert all(p.reflexive for p in ranked.pairs)  # each races itself, but not each other


def test_severity_ordering_puts_high_first():
    a = _m("A", MemberAccess(8, OP_STORE, seq=0))  # writer at 8
    b = _m("B", MemberAccess(8, OP_LOAD, seq=0))   # reader at 8 -> medium pair
    c = _m("C", MemberAccess(8, OP_STORE, seq=0))  # writer at 8 -> high pairs
    ranked = rank_pairs(_coclass(a, b, c), CONCURRENT)
    severities = [p.severity for p in ranked.pairs]
    assert severities == sorted(severities, key=lambda s: 0 if s == SEVERITY_HIGH else 1)


def test_pair_cap_reports_at_least(monkeypatch):
    monkeypatch.setattr(pairs_module, "MAX_PAIRS", 1)
    a = _m("A", MemberAccess(8, OP_STORE, seq=0))
    b = _m("B", MemberAccess(8, OP_STORE, seq=0))
    ranked = rank_pairs(_coclass(a, b), CONCURRENT)
    assert any("at least" in w for w in ranked.warnings)


def test_accessor_cap_reports_at_least(monkeypatch):
    monkeypatch.setattr(pairs_module, "MAX_ACCESSORS_PER_OFFSET", 1)
    a = _m("A", MemberAccess(8, OP_STORE, seq=0))
    b = _m("B", MemberAccess(8, OP_STORE, seq=0))
    ranked = rank_pairs(_coclass(a, b), CONCURRENT)
    assert any("methods" in w for w in ranked.warnings)


def test_write_write_with_a_protected_partner_is_not_called_unsynchronised():
    # Regression: only the unprotected writer is unsynchronised; a lock-dominated
    # partner must not be described as a second unsynchronised writer.
    a = _m("A", MemberAccess(0, OP_STORE, seq=0))
    b = _m("B", MemberAccess(0, OP_STORE, seq=0, dominated_by_lock=True, lock="EnterCriticalSection"))
    ranked = rank_pairs(_coclass(a, b), CONCURRENT)
    cross = next(p for p in ranked.pairs if not p.reflexive)
    assert cross.access_kind == "write-write" and cross.severity == SEVERITY_HIGH
    assert "two unsynchronised writers" not in cross.rationale
    assert "races a concurrent write" in cross.rationale


def test_two_unprotected_stores_keep_the_unsynchronised_wording():
    a = _m("A", MemberAccess(0, OP_STORE, seq=0))
    b = _m("B", MemberAccess(0, OP_STORE, seq=0))
    ranked = rank_pairs(_coclass(a, b), CONCURRENT)
    cross = next(p for p in ranked.pairs if not p.reflexive)
    assert "two unsynchronised writers" in cross.rationale


def test_race_pair_sort_key():
    a = _m("A", MemberAccess(8, OP_STORE, seq=0))
    ranked = rank_pairs(_coclass(a), CONCURRENT)
    assert ranked.pairs[0].sort_key[0] == 0


def test_pair_cap_equal_to_the_exact_count_gives_no_warning(monkeypatch):
    # Regression: the cap used to report "at least N+1" when exactly N pairs existed.
    a = _m("A", MemberAccess(8, OP_STORE, seq=0))
    b = _m("B", MemberAccess(8, OP_STORE, seq=0))
    exact = len(rank_pairs(_coclass(a, b), CONCURRENT).pairs)
    assert exact == 3
    monkeypatch.setattr(pairs_module, "MAX_PAIRS", exact)
    ranked = rank_pairs(_coclass(a, b), CONCURRENT)
    assert len(ranked.pairs) == exact
    assert ranked.warnings == ()


def test_pair_cap_never_overshoots(monkeypatch):
    # Regression: the cap was checked only after a writer's inner loop.
    monkeypatch.setattr(pairs_module, "MAX_PAIRS", 5)
    methods = [_m(f"M{i}", MemberAccess(8, OP_STORE, seq=0)) for i in range(10)]
    ranked = rank_pairs(_coclass(*methods), CONCURRENT)
    assert len(ranked.pairs) == 5
    assert ranked.warnings == ("emitted the 5 most severe pairs; at least 6 racing pairs exist",)


def test_pair_cap_drops_medium_pairs_before_high_ones(monkeypatch):
    # Regression: truncation followed offset order, so medium pairs at a low
    # offset survived while high pairs at a higher offset were dropped.
    low_writer = _m("W", MemberAccess(8, OP_STORE, seq=0))
    readers = [_m(f"R{i}", MemberAccess(8, OP_LOAD, seq=0)) for i in range(4)]
    high_a = _m("H1", MemberAccess(0x40, OP_STORE, seq=0))
    high_b = _m("H2", MemberAccess(0x40, OP_STORE, seq=0))
    coclass = _coclass(low_writer, *readers, high_a, high_b)
    full = rank_pairs(coclass, CONCURRENT).pairs
    high_count = sum(1 for p in full if p.severity == SEVERITY_HIGH)
    assert high_count == 4 and len(full) == 8  # W self, H1 self, H2 self, H1-H2; four W-R medium
    monkeypatch.setattr(pairs_module, "MAX_PAIRS", high_count)
    ranked = rank_pairs(coclass, CONCURRENT)
    assert [p.severity for p in ranked.pairs] == [SEVERITY_HIGH] * high_count
    assert any(p.offset == 0x40 and not p.reflexive for p in ranked.pairs)
    assert any("at least" in w for w in ranked.warnings)


def test_two_pass_ranking_matches_every_conflicting_pair():
    a = _m("A", MemberAccess(8, OP_LOAD, seq=0), MemberAccess(8, OP_STORE, seq=1))  # RMW writer
    b = _m("B", MemberAccess(8, OP_STORE, seq=0))  # plain writer
    c = _m("C", MemberAccess(8, OP_LOAD, seq=0))  # reader
    d = _m("D", MemberAccess(8, OP_STORE, seq=0, dominated_by_lock=True))  # protected writer
    ranked = rank_pairs(_coclass(a, b, c, d), CONCURRENT)
    keys = sorted((p.method_a, p.method_b) for p in ranked.pairs)
    assert keys == sorted([("A", "A"), ("B", "B"), ("A", "B"), ("A", "C"), ("A", "D"), ("B", "C"), ("B", "D")])
    severity = {(p.method_a, p.method_b): p.severity for p in ranked.pairs}
    assert severity[("A", "C")] == SEVERITY_HIGH and severity[("B", "C")] == SEVERITY_MEDIUM


def test_constructor_and_destructor_writes_are_not_paired():
    # The vtable pointer at this+0x0 and the members the constructor sets up are
    # written while no other thread can reach the object (and again once the
    # last reference is gone), so neither the reflexive self-pairs nor the pairs
    # with the real methods may be reported.
    ctor = _m("CFoo::CFoo", MemberAccess(0, OP_STORE, seq=0), MemberAccess(8, OP_STORE, seq=1))
    dtor = _m("CFoo::~CFoo", MemberAccess(0, OP_STORE, seq=0), MemberAccess(8, OP_STORE, seq=1))
    deleting = _m("CFoo::`vector deleting destructor'", MemberAccess(0, OP_STORE, seq=0))
    mangled = _m("??1CFoo@@QEAA@XZ", MemberAccess(8, OP_STORE, seq=0))
    reader = _m("CFoo::Get", MemberAccess(0, OP_LOAD, seq=0), MemberAccess(8, OP_LOAD, seq=1))
    ranked = rank_pairs(_coclass(ctor, dtor, deleting, mangled, reader), CONCURRENT)
    assert ranked.pairs == ()
    assert ranked.warnings == ()


def test_lifetime_methods_do_not_hide_a_real_method_race():
    ctor = _m("CFoo::CFoo", MemberAccess(8, OP_STORE, seq=0))
    bump = _m("CFoo::Bump", MemberAccess(8, OP_LOAD, seq=0), MemberAccess(8, OP_STORE, seq=1))
    get = _m("CFoo::Get", MemberAccess(8, OP_LOAD, seq=0))
    ranked = rank_pairs(_coclass(ctor, bump, get), CONCURRENT)
    assert [(p.method_a, p.method_b, p.reflexive) for p in ranked.pairs] == [
        ("CFoo::Bump", "CFoo::Bump", True),
        ("CFoo::Bump", "CFoo::Get", False),
    ]


@pytest.mark.parametrize("name", [
    "CFoo::CFoo",
    "CFoo::~CFoo",
    "ns::CFoo<int>::CFoo",
    "ns::CFoo<int>::CFoo<int>",
    "public: __cdecl ns::CFoo::CFoo(void)",
    "public: virtual __cdecl CFoo::~CFoo(void)",
    "std::wstring::wstring",
    "std::wstring::~basic_string<wchar_t,struct std::char_traits<wchar_t>,class std::allocator<wchar_t> >",
    "type_info::`scalar deleting destructor'",
    "`anonymous namespace'::CFoo::CFoo",
    "??0CFoo@@QEAA@XZ",
    "??1?$Array@K@@QEAA@XZ",
    "??_GCFoo@@UEAAPEAXI@Z",
    "??_ECFoo@@UEAAPEAXI@Z",
    "??_DCFoo@@QEAAXXZ",
])
def test_is_lifetime_method_recognises_constructors_and_destructors(name):
    assert pairs_module.is_lifetime_method(name) is True


@pytest.mark.parametrize("name", [
    "",
    None,
    "CFoo",
    "~CFoo",
    "Release",
    "sub_1800010a0",
    "CFoo::Release",
    "CFoo::CFooHelper",
    "CFoo<int>::Get",
    "ns::CFoo::operator=",
    "wil::details::GetContextAndNotifyFailure",
    "`anonymous namespace'::CFoo::Bar",
    "CFoo::Get(class CFoo::CFoo)",
    "::CFoo",
    "CFoo::",
    "?Release@CFoo@@UEAAKXZ",
    "?? 0",
])
def test_is_lifetime_method_rejects_other_names(name):
    assert pairs_module.is_lifetime_method(name) is False
