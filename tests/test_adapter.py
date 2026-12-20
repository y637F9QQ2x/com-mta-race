from __future__ import annotations

import binaryninja as bn
import pytest
from ilbuild import Coclass

from com_mta_race import bn_adapter as adapter
from com_mta_race.core.model import OP_LOAD, OP_STORE


def _members(co, func, this):
    _, identity = adapter.coclass_of(func)
    return adapter.method_members(co.bv, func, identity)


def test_coclass_of_recognises_a_this_pointer():
    co = Coclass("CSample")
    func, this, _ = co.method("M")
    found = adapter.coclass_of(func)
    assert found is not None
    assert found[0] == "CSample"


def test_coclass_of_rejects_non_methods():
    co = Coclass("CSample")
    plain = co.bv.add_function(0xA000, name="helper")  # no parameters
    assert adapter.coclass_of(plain) is None
    scalar = co.bv.add_function(0xA100, name="g")
    scalar.add_variable("n", bn.Type.int(4), parameter=True)
    assert adapter.coclass_of(scalar) is None


def test_unlocked_read_modify_write_is_extracted():
    co = Coclass("CSample")
    func, this, h = co.method("Increment")
    body = h.assign(h.deref_field(h.var(this), 8), h.add(h.deref_field(h.var(this), 8), h.const(1)))
    h.install([body])
    members, truncated = _members(co, func, this)
    assert not truncated
    ops_at_8 = [m for m in members if m["offset"] == 8]
    assert {m["op"] for m in ops_at_8} == {OP_LOAD, OP_STORE}
    store = next(m for m in ops_at_8 if m["op"] == OP_STORE)
    load = next(m for m in ops_at_8 if m["op"] == OP_LOAD)
    assert store["dominated_by_lock"] is False and store["atomic"] is False
    assert load["seq"] < store["seq"]  # the read precedes the write


def test_critical_section_dominates_the_store():
    co = Coclass("CSample")
    func, this, h = co.method("Guarded")
    co.lock("EnterCriticalSection", 0x9000)
    co.lock("LeaveCriticalSection", 0x9008)
    h.install([
        h.call(h.const_ptr(0x9000)),
        h.assign(h.deref_field(h.var(this), 8), h.const(1)),
        h.call(h.const_ptr(0x9008)),
    ])
    members, _ = _members(co, func, this)
    store = next(m for m in members if m["op"] == OP_STORE)
    assert store["dominated_by_lock"] is True


def test_lock_resolved_through_a_function_when_no_symbol():
    co = Coclass("CSample")
    func, this, h = co.method("Guarded")
    co.bv.add_function(0x9000, name="EnterCriticalSection")
    h.install([
        h.call(h.const_ptr(0x9000)),
        h.assign(h.deref_field(h.var(this), 8), h.const(1)),
    ])
    members, _ = _members(co, func, this)
    assert next(m for m in members if m["op"] == OP_STORE)["dominated_by_lock"] is True


def test_interlocked_access_is_atomic():
    co = Coclass("CSample")
    func, this, h = co.method("AtomicInc")
    co.lock("_InterlockedIncrement", 0x9100)
    h.install([h.call(h.const_ptr(0x9100), [h.address_of(h.deref_field(h.var(this), 8))])])
    members, _ = _members(co, func, this)
    assert members and all(m["atomic"] is True for m in members if m["offset"] == 8)


def test_struct_field_access_counts():
    co = Coclass("CSample")
    func, this, h = co.method("ViaStructField")
    h.install([h.assign(h.struct_field(h.var(this), 16), h.const(1))])
    members, _ = _members(co, func, this)
    assert any(m["offset"] == 16 and m["op"] == OP_STORE for m in members)


def test_ssa_var_base_is_recognised():
    co = Coclass("CSample")
    func, this, h = co.method("SsaForm")
    body = [h.assign(h.deref_field(h.var_ssa(this, 1), 8), h.const(1))]
    h.install(body, ssa=True)
    members, _ = _members(co, func, this)
    assert any(m["offset"] == 8 and m["op"] == OP_STORE for m in members)


def test_node_cap_truncates(monkeypatch):
    monkeypatch.setattr(adapter, "MAX_NODES_PER_METHOD", 1)
    co = Coclass("CSample")
    func, this, h = co.method("Big")
    h.install([h.assign(h.deref_field(h.var(this), 8), h.const(1))])
    _, truncated = _members(co, func, this)
    assert truncated is True


def test_coclass_payloads_and_analyze_view():
    co = Coclass("CSample", threading="Both")
    func, this, h = co.method("Increment")
    h.install([h.assign(h.deref_field(h.var(this), 8), h.add(h.deref_field(h.var(this), 8), h.const(1)))])
    func2, this2, h2 = co.method("Reset")
    h2.install([h2.assign(h2.deref_field(h2.var(this2), 8), h2.const(0))])
    payloads = adapter.coclass_payloads(co.bv, "Both")
    assert len(payloads) == 1
    assert payloads[0]["coclass"] == "CSample" and payloads[0]["threading_model"] == "Both"
    assert len(payloads[0]["methods"]) == 2
    reports = adapter.analyze_view(co.bv, "Both")
    assert len(reports) == 1
    assert reports[0].coclass == "CSample"
    assert any(pair.offset == 8 for pair in reports[0].pairs)


def test_methods_without_members_are_dropped():
    co = Coclass("CSample")
    func, this, h = co.method("Empty")
    h.install([h.ret()])
    assert adapter.coclass_payloads(co.bv, "Both") == []


def test_should_stop_ends_the_scan_early():
    co = Coclass("CSample")
    func, this, h = co.method("M")
    h.install([h.assign(h.deref_field(h.var(this), 8), h.const(1))])
    payloads = adapter.coclass_payloads(co.bv, "Both", should_stop=lambda: True)
    assert payloads == []


def test_member_cap_truncation_is_surfaced(monkeypatch):
    # Regression: a method whose member walk was cut short must not be reported
    # as complete; the cap is logged at warn and noted in the report.
    monkeypatch.setattr(adapter, "MAX_MEMBERS_PER_METHOD", 1)
    co = Coclass("CSample", threading="Both")
    func, this, h = co.method("Big")
    h.install([h.assign(h.deref_field(h.var(this), 8), h.add(h.deref_field(h.var(this), 8), h.const(1)))])
    reports = adapter.analyze_view(co.bv, "Both")
    assert reports and any("capped" in w for w in reports[0].warnings)
    assert bn.logs("warn", "capped")


def test_dropped_methods_are_surfaced(monkeypatch):
    # Regression: methods dropped past the cap must be noted, not silently omitted.
    monkeypatch.setattr(adapter, "MAX_METHODS", 1)
    co = Coclass("CSample", threading="Both")
    for name in ("A", "B"):
        func, this, h = co.method(name)
        h.install([h.assign(h.deref_field(h.var(this), 8), h.const(1))])
    reports = adapter.analyze_view(co.bv, "Both")
    assert reports and any("at least 2 methods" in w for w in reports[0].warnings)


def test_log_helpers_write_to_the_log():
    adapter.log_info("hello")
    adapter.log_warn("careful")
    adapter.log_error("boom")
    assert bn.logs("info", "hello") and bn.logs("warn", "careful") and bn.logs("error", "boom")
