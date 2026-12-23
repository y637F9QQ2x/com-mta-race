"""Access addresses through the core, and the bounded per-offset accessor warning."""

from __future__ import annotations

import random

import pytest

from com_mta_race.core import pairs as pairs_module
from com_mta_race.core.apartment import classify_threading_model
from com_mta_race.core.errors import ParseError
from com_mta_race.core.model import MAX_ADDRESS, Coclass, MemberAccess, Method, OP_LOAD, OP_STORE, is_address
from com_mta_race.core.normalize import normalize_coclass
from com_mta_race.core.pairs import rank_pairs
from com_mta_race.core.report import analyze
from com_mta_race.core.rmw import method_offset_use

CONCURRENT = classify_threading_model("Both")


def _payload(*methods):
    return {"coclass": "CSample", "threading_model": "Both",
            "methods": [{"name": name, "members": members} for name, members in methods]}


def test_member_access_address_validation():
    assert MemberAccess(8, OP_STORE).address is None
    assert MemberAccess(8, OP_STORE, address=0x1000).address == 0x1000
    assert is_address(0) and is_address(MAX_ADDRESS) and not is_address(-1) and not is_address(True)
    for bad in (-1, MAX_ADDRESS + 1, True, "0x10", 1.5):
        with pytest.raises(ValueError):
            MemberAccess(8, OP_STORE, address=bad)


def test_normalize_keeps_a_valid_address_and_drops_an_unusable_one():
    result = normalize_coclass(_payload(("M", [
        {"offset": 8, "op": "store", "address": 0x401000},
        {"offset": 8, "op": "load", "address": -5},
        {"offset": 8, "op": "load", "address": "x"},
        {"offset": 8, "op": "load", "address": None},
    ])))
    accesses = result.coclass.methods[0].accesses
    assert [access.address for access in accesses] == [0x401000, None, None, None]
    assert any("2 member accesses: address unusable" in w for w in result.warnings)


def test_offset_use_takes_the_first_unprotected_store_address_in_order():
    method = Method("M", (
        MemberAccess(8, OP_STORE, seq=2, address=0x30),
        MemberAccess(8, OP_STORE, seq=0, dominated_by_lock=True, address=0x10),
        MemberAccess(8, OP_STORE, seq=1, address=0x20),
        MemberAccess(16, OP_STORE, seq=3),
        MemberAccess(24, OP_LOAD, seq=4, address=0x40),
    ))
    use = method_offset_use(method)
    assert use[8].store_address == 0x20
    assert use[16].store_address is None and use[24].store_address is None


def test_pairs_carry_the_unprotected_writer_address():
    writer = Method("W", (MemberAccess(8, OP_STORE, seq=0, address=0x500),))
    guarded = Method("G", (MemberAccess(8, OP_STORE, seq=0, dominated_by_lock=True, address=0x600),))
    reader = Method("R", (MemberAccess(8, OP_LOAD, seq=0, address=0x700),))
    ranked = rank_pairs(Coclass("C", "Both", (guarded, writer, reader)), CONCURRENT)
    assert ranked.pairs and all(pair.address == 0x500 for pair in ranked.pairs)


def test_pairs_without_addresses_have_none():
    a = Method("A", (MemberAccess(8, OP_STORE, seq=0),))
    ranked = rank_pairs(Coclass("C", "Both", (a,)), CONCURRENT)
    assert ranked.pairs[0].address is None


def test_rows_and_rendering_show_the_address_only_when_known():
    with_address = analyze(_payload(
        ("Inc", [{"offset": 8, "op": "load", "seq": 0}, {"offset": 8, "op": "store", "seq": 1, "address": 0x401A}]),
        ("Reset", [{"offset": 8, "op": "store"}]),
        ("Clear", [{"offset": 16, "op": "store"}]),
    ))
    rows = with_address.rows()
    assert any(row.get("address") == 0x401A for row in rows)
    assert any("address" not in row for row in rows)
    markdown = with_address.markdown()
    assert "| Store at |" in markdown and "`0x401a`" in markdown and "| - |" in markdown
    assert "store at 0x401a" in with_address.plaintext()
    without = analyze(_payload(("Reset", [{"offset": 8, "op": "store"}])))
    assert all("address" not in row for row in without.rows())
    assert "Store at" not in without.markdown() and "store at" not in without.plaintext()


def test_one_capped_offset_keeps_the_per_offset_wording(monkeypatch):
    monkeypatch.setattr(pairs_module, "MAX_ACCESSORS_PER_OFFSET", 1)
    methods = tuple(Method(f"M{i}", (MemberAccess(8, OP_STORE),)) for i in range(3))
    ranked = rank_pairs(Coclass("C", "Both", methods), CONCURRENT)
    assert ranked.warnings[0] == "offset 0x8: considered 1 of at least 3 methods"


def test_many_capped_offsets_give_one_counted_warning(monkeypatch):
    monkeypatch.setattr(pairs_module, "MAX_ACCESSORS_PER_OFFSET", 1)
    methods = []
    for i in range(4):
        accesses = [MemberAccess(offset, OP_STORE, seq=n) for n, offset in enumerate(range(0, 0x100, 8))]
        if i < 2:
            accesses.append(MemberAccess(0x200, OP_STORE, seq=99))
        methods.append(Method(f"M{i}", tuple(accesses)))
    ranked = rank_pairs(Coclass("C", "Both", tuple(methods)), CONCURRENT)
    capped = [w for w in ranked.warnings if "considered" in w]
    assert capped == ["33 offsets: considered 1 methods each; the busiest, offset 0x0, has at least 4 methods"]


def test_fuzz_addresses_raise_only_parse_errors():
    r = random.Random(0xADD5)
    values = [None, 0, 1, -1, 0x401000, MAX_ADDRESS, MAX_ADDRESS + 1, True, False, "0x1", 2.5, [], {}]
    for _ in range(2000):
        members = []
        for _ in range(r.randrange(0, 6)):
            entry = {"offset": r.choice([0, 8, 16, -1, "x"]), "op": r.choice(["load", "store", "poke", 3])}
            if r.random() < 0.8:
                entry["address"] = r.choice(values)
            if r.random() < 0.3:
                entry["dominated_by_lock"] = r.choice([True, False, 1])
            members.append(entry)
        payload = _payload(("A", members), ("B", list(reversed(members))))
        if r.random() < 0.05:
            payload["methods"] = r.choice(["x", 5])
        try:
            report = analyze(payload)
        except ParseError:
            continue
        for pair in report.pairs:
            assert pair.address is None or is_address(pair.address)
        for row in report.rows():
            assert "address" not in row or is_address(row["address"])
        assert isinstance(report.markdown(), str) and isinstance(report.plaintext(), str)


def test_store_address_is_the_first_unprotected_store_with_a_known_address():
    # Documents the semantics: an earlier unprotected store without an address is
    # skipped, and a protected store's address is never used.
    method = Method("M", (
        MemberAccess(8, OP_STORE, dominated_by_lock=True, seq=0, address=0x1000),
        MemberAccess(8, OP_STORE, seq=1),
        MemberAccess(8, OP_STORE, seq=2, address=0x2000),
        MemberAccess(8, OP_STORE, seq=3, address=0x3000),
    ))
    assert method_offset_use(method)[8].store_address == 0x2000
