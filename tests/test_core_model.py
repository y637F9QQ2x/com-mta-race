from __future__ import annotations

import pytest

from com_mta_race.core.model import (
    MAX_OFFSET,
    MAX_SEQ,
    OP_LOAD,
    OP_STORE,
    Coclass,
    MemberAccess,
    Method,
    is_int,
    is_name,
    is_offset,
)


def test_helpers():
    assert is_int(5) and not is_int(True) and not is_int(1.0)
    assert is_offset(0) and is_offset(MAX_OFFSET) and not is_offset(-1) and not is_offset(MAX_OFFSET + 1)
    assert not is_offset(True)
    assert is_name("x") and not is_name("") and not is_name("a\nb") and not is_name("a\x00")
    assert not is_name(5)


def test_member_access_defaults_and_properties():
    access = MemberAccess(offset=8, op=OP_STORE)
    assert access.is_store and not access.is_load
    assert access.dominated_by_lock is False and access.atomic is False and access.lock == "" and access.seq == 0
    load = MemberAccess(offset=8, op=OP_LOAD, dominated_by_lock=True, lock="EnterCriticalSection", atomic=False, seq=3)
    assert load.is_load and load.seq == 3


@pytest.mark.parametrize(
    "kwargs, exc",
    [
        ({"offset": -1, "op": OP_LOAD}, ValueError),
        ({"offset": MAX_OFFSET + 1, "op": OP_LOAD}, ValueError),
        ({"offset": 0, "op": "poke"}, ValueError),
        ({"offset": 0, "op": OP_LOAD, "dominated_by_lock": 1}, TypeError),
        ({"offset": 0, "op": OP_LOAD, "atomic": "yes"}, TypeError),
        ({"offset": 0, "op": OP_LOAD, "lock": 5}, ValueError),
        ({"offset": 0, "op": OP_LOAD, "lock": "x" * 2000}, ValueError),
        ({"offset": 0, "op": OP_LOAD, "seq": -1}, ValueError),
        ({"offset": 0, "op": OP_LOAD, "seq": MAX_SEQ + 1}, ValueError),
    ],
)
def test_member_access_validation(kwargs, exc):
    with pytest.raises(exc):
        MemberAccess(**kwargs)


def test_method_validation_and_offsets():
    method = Method("M", (MemberAccess(8, OP_LOAD), MemberAccess(16, OP_STORE)))
    assert method.offsets == frozenset({8, 16})
    with pytest.raises(ValueError):
        Method("", ())
    with pytest.raises(TypeError):
        Method("M", [MemberAccess(8, OP_LOAD)])  # not a tuple
    with pytest.raises(TypeError):
        Method("M", ("notanaccess",))


def test_coclass_validation():
    coclass = Coclass("CFoo", "Both", (Method("M", ()),))
    assert coclass.name == "CFoo" and coclass.dropped_methods == 0
    with pytest.raises(ValueError):
        Coclass("", "Both", ())
    with pytest.raises(ValueError):
        Coclass("CFoo", 5, ())  # threading_model not a str
    with pytest.raises(TypeError):
        Coclass("CFoo", "Both", [Method("M", ())])
    with pytest.raises(TypeError):
        Coclass("CFoo", "Both", ("bad",))
    with pytest.raises(ValueError):
        Coclass("CFoo", "Both", (), dropped_methods=-1)
