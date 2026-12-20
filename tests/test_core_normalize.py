from __future__ import annotations

import pytest

from com_mta_race.core.errors import ParseError
from com_mta_race.core.model import MAX_MEMBERS_PER_METHOD, MAX_METHODS, OP_LOAD, OP_STORE
from com_mta_race.core.normalize import normalize_coclass


def test_minimal_payload():
    result = normalize_coclass({"methods": []})
    assert result.coclass.name == "coclass"
    assert result.coclass.threading_model == ""
    assert result.coclass.methods == ()
    assert result.warnings == ()


def test_full_payload():
    payload = {
        "coclass": "CFoo",
        "threading_model": "Both",
        "methods": [
            {
                "name": "Add",
                "members": [
                    {"offset": 8, "op": "load"},
                    {"offset": 8, "op": "write", "dominated_by_lock": True, "lock": "EnterCriticalSection",
                     "atomic": False, "seq": 2},
                ],
            }
        ],
    }
    result = normalize_coclass(payload)
    coclass = result.coclass
    assert coclass.name == "CFoo" and coclass.threading_model == "Both"
    assert len(coclass.methods) == 1
    method = coclass.methods[0]
    assert method.name == "Add"
    assert method.accesses[0].op == OP_LOAD and method.accesses[0].seq == 0
    assert method.accesses[1].op == OP_STORE and method.accesses[1].dominated_by_lock is True
    assert method.accesses[1].seq == 2 and method.accesses[1].lock == "EnterCriticalSection"


def test_op_aliases_and_seq_fallback():
    payload = {"methods": [{"name": "M", "members": [
        {"offset": 0, "op": "READ"}, {"offset": 0, "op": "Set"}, {"offset": 0, "op": "r"}]}]}
    ops = [access.op for access in normalize_coclass(payload).coclass.methods[0].accesses]
    assert ops == [OP_LOAD, OP_STORE, OP_LOAD]


def test_bad_members_are_skipped_not_fatal():
    payload = {"methods": [{"name": "M", "members": [
        "notamap",
        {"offset": "x", "op": "load"},
        {"offset": 8, "op": "nope"},
        {"offset": 8, "op": "load"},
        {"offset": -1, "op": "load"},
    ]}]}
    method = normalize_coclass(payload).coclass.methods[0]
    assert len(method.accesses) == 1 and method.accesses[0].offset == 8


def test_bad_method_entries_warn_and_skip():
    payload = {"methods": ["notamap", {"name": "Good", "members": []}]}
    result = normalize_coclass(payload)
    assert [m.name for m in result.coclass.methods] == ["Good"]
    assert any("not a mapping" in w for w in result.warnings)


def test_members_not_a_list_is_tolerated_with_warning():
    result = normalize_coclass({"methods": [{"name": "M", "members": "oops"}]})
    assert result.coclass.methods[0].accesses == ()
    assert any("members is not a list" in w for w in result.warnings)


def test_missing_method_name_is_synthesised():
    result = normalize_coclass({"methods": [{"members": []}, {"name": "", "members": []}]})
    assert [m.name for m in result.coclass.methods] == ["method_0", "method_1"]


def test_strict_boolean_reading():
    payload = {"methods": [{"name": "M", "members": [
        {"offset": 0, "op": "store", "dominated_by_lock": 1, "atomic": "yes"}]}]}
    access = normalize_coclass(payload).coclass.methods[0].accesses[0]
    assert access.dominated_by_lock is False and access.atomic is False


@pytest.mark.parametrize("payload", [None, 5, "x", [1, 2]])
def test_non_mapping_payload_raises(payload):
    with pytest.raises(ParseError):
        normalize_coclass(payload)


def test_bad_threading_model_type_raises():
    with pytest.raises(ParseError):
        normalize_coclass({"threading_model": 5, "methods": []})


@pytest.mark.parametrize("methods", ["x", b"x", 5, {"a": 1}])
def test_bad_methods_field_raises(methods):
    with pytest.raises(ParseError):
        normalize_coclass({"methods": methods})


def test_methods_absent_is_empty():
    assert normalize_coclass({"coclass": "C"}).coclass.methods == ()


def test_method_cap_reports_at_least():
    methods = [{"name": f"M{i}", "members": []} for i in range(MAX_METHODS + 5)]
    result = normalize_coclass({"methods": methods})
    assert len(result.coclass.methods) == MAX_METHODS
    assert result.coclass.dropped_methods == 5
    assert any(f"at least {MAX_METHODS + 5}" in w for w in result.warnings)


def test_member_cap_reports_at_least():
    members = [{"offset": 0, "op": "load"} for _ in range(MAX_MEMBERS_PER_METHOD + 3)]
    result = normalize_coclass({"methods": [{"name": "M", "members": members}]})
    assert len(result.coclass.methods[0].accesses) == MAX_MEMBERS_PER_METHOD
    assert any("at least" in w for w in result.warnings)


def test_all_invalid_methods_are_bounded_in_work_and_warnings():
    # Regression: the method cap must bound examined entries, not kept ones, so
    # a huge all-invalid list cannot iterate or warn without bound.
    oversized = MAX_METHODS * 4
    result = normalize_coclass({"methods": [0] * oversized})
    assert result.coclass.methods == ()
    assert result.coclass.dropped_methods == oversized - MAX_METHODS
    # Skips collapse to a few counted summaries, never one warning per entry.
    assert len(result.warnings) <= 4
    assert any("not a mapping" in w for w in result.warnings)
    assert any(f"at least {oversized}" in w for w in result.warnings)


def test_oversized_invalid_members_list_is_bounded():
    # Regression: the per-method member cap must bound examined entries, not kept
    # ones, so an invalid oversized members list is read at most to the cap.
    oversized = MAX_MEMBERS_PER_METHOD * 4
    result = normalize_coclass({"methods": [{"name": "M", "members": [0] * oversized}]})
    method = result.coclass.methods[0]
    assert method.accesses == ()
    assert any("at least" in w and "capped" in w for w in result.warnings)


def test_warning_channel_stays_bounded_across_input_scale():
    # Functional DoS guard: the warning count does not grow with input length.
    small = normalize_coclass({"methods": [0] * (MAX_METHODS + 1)})
    large = normalize_coclass({"methods": [0] * (MAX_METHODS * 100)})
    assert len(small.warnings) == len(large.warnings)
    assert len(large.warnings) <= 4


def test_repr_is_informative():
    assert "coclass" in repr(normalize_coclass({"methods": []}))
