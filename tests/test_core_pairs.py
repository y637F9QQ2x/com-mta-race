from __future__ import annotations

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
