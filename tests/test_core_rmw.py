from __future__ import annotations

from com_mta_race.core.model import OP_LOAD, OP_STORE, MemberAccess, Method
from com_mta_race.core.rmw import find_rmw, method_offset_use


def _method(*accesses):
    return Method("M", tuple(accesses))


def test_read_then_write_is_an_rmw():
    method = _method(MemberAccess(8, OP_LOAD, seq=0), MemberAccess(8, OP_STORE, seq=1))
    findings = find_rmw(method)
    assert len(findings) == 1
    assert findings[0].offset == 8 and findings[0].load_seq == 0 and findings[0].store_seq == 1
    assert findings[0].method == "M"


def test_write_then_read_is_not_an_rmw():
    method = _method(MemberAccess(8, OP_STORE, seq=0), MemberAccess(8, OP_LOAD, seq=1))
    assert find_rmw(method) == ()


def test_protected_store_is_not_an_rmw():
    method = _method(MemberAccess(8, OP_LOAD, seq=0), MemberAccess(8, OP_STORE, seq=1, dominated_by_lock=True))
    assert find_rmw(method) == ()


def test_atomic_store_is_not_an_rmw():
    method = _method(MemberAccess(8, OP_LOAD, seq=0), MemberAccess(8, OP_STORE, seq=1, atomic=True))
    assert find_rmw(method) == ()


def test_seq_order_decides_not_list_order():
    # listed store-first, but seq says the load comes first
    method = _method(MemberAccess(8, OP_STORE, seq=5), MemberAccess(8, OP_LOAD, seq=1))
    findings = find_rmw(method)
    assert len(findings) == 1 and findings[0].load_seq == 1 and findings[0].store_seq == 5


def test_only_first_rmw_per_offset():
    method = _method(
        MemberAccess(8, OP_LOAD, seq=0),
        MemberAccess(8, OP_STORE, seq=1),
        MemberAccess(8, OP_STORE, seq=2),
    )
    assert len(find_rmw(method)) == 1


def test_offset_use_summary():
    method = _method(
        MemberAccess(8, OP_LOAD, seq=0),
        MemberAccess(8, OP_STORE, seq=1),
        MemberAccess(16, OP_STORE, seq=2, dominated_by_lock=True),
        MemberAccess(24, OP_LOAD, seq=3),
        MemberAccess(32, OP_STORE, seq=4),
    )
    use = method_offset_use(method)
    assert set(use) == {8, 16, 24, 32}
    assert use[8].has_load and use[8].has_store and use[8].has_unprotected_store and use[8].has_unprotected_rmw
    assert use[8].writes
    assert use[16].has_store and not use[16].has_unprotected_store and not use[16].has_unprotected_rmw
    assert use[24].has_load and not use[24].has_store
    assert use[32].has_unprotected_store and not use[32].has_unprotected_rmw


def test_empty_method():
    assert find_rmw(_method()) == ()
    assert method_offset_use(_method()) == {}
