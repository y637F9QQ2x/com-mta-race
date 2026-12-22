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


def test_interlocked_call_does_not_mark_a_later_plain_store_atomic():
    # Regression: InterlockedIncrement(&this->m_cRef); this->m_cRef = 0 marked the
    # plain store atomic for the rest of the method and hid the race.
    co = Coclass("CSample")
    func, this, h = co.method("AddRefThenReset")
    co.lock("_InterlockedIncrement", 0x9100)
    h.install([
        h.call(h.const_ptr(0x9100), [h.address_of(h.deref_field(h.var(this), 8))]),
        h.assign(h.deref_field(h.var(this), 8), h.const(0)),
    ])
    members, _ = _members(co, func, this)
    at_8 = [m for m in members if m["offset"] == 8]
    assert [(m["op"], m["atomic"]) for m in at_8] == [(OP_STORE, True), (OP_STORE, False)]
    report = adapter.analyze_view(co.bv, "Both")[0]
    assert any(p.offset == 8 for p in report.pairs)


def test_plain_access_before_an_interlocked_call_is_not_atomic():
    co = Coclass("CSample")
    func, this, h = co.method("ReadThenAtomic")
    co.lock("InterlockedExchange", 0x9100)
    h.install([
        h.assign(h.deref_field(h.var(this), 8), h.const(5)),
        h.call(h.const_ptr(0x9100), [h.address_of(h.deref_field(h.var(this), 8)), h.const(1)]),
    ])
    members, _ = _members(co, func, this)
    assert [m["atomic"] for m in members if m["offset"] == 8] == [False, True]


def test_taking_a_member_address_is_not_a_load():
    # Regression: EnterCriticalSection(&this->cs) and memset(&this->buf, ...) were
    # recorded as loads of the member.
    co = Coclass("CSample")
    func, this, h = co.method("Guarded")
    co.lock("EnterCriticalSection", 0x9000)
    co.lock("LeaveCriticalSection", 0x9008)
    co.lock("memset", 0x9010)
    h.install([
        h.call(h.const_ptr(0x9000), [h.address_of(h.deref_field(h.var(this), 0x10))]),
        h.assign(h.deref_field(h.var(this), 8), h.const(1)),
        h.call(h.const_ptr(0x9008), [h.address_of(h.deref_field(h.var(this), 0x10))]),
        h.call(h.const_ptr(0x9010), [h.address_of(h.deref_field(h.var(this), 0x40)), h.const(0), h.const(16)]),
    ])
    members, _ = _members(co, func, this)
    assert {m["offset"] for m in members} == {8}
    assert members[0]["op"] == OP_STORE and members[0]["dominated_by_lock"] is True


def _untyped(name, type_text="void*"):
    co = Coclass(name)
    func, this, h = co.method("M", this_type=bn.Type(bn.TypeClass.PointerTypeClass, 8, type_text))
    return co, func, this, h


def test_untyped_this_deref_of_add_is_a_member_access():
    co, func, this, h = _untyped("CUntyped")
    h.install([h.assign(h.deref(h.add(h.var(this), h.const(8))), h.add(h.deref(h.add(h.const(8), h.var(this))), h.const(1)))])
    members, _ = _members(co, func, this)
    assert [(m["offset"], m["op"]) for m in members] == [(8, OP_LOAD), (8, OP_STORE)]
    report = adapter.analyze_view(co.bv, "Both")[0]
    assert report.coclass == "void" and report.rmw and report.rmw[0].offset == 8


def test_untyped_this_plain_deref_is_offset_zero_and_ssa_is_recognised():
    co, func, this, h = _untyped("CUntyped")
    h.install([
        h.assign(h.deref_ssa(h.var_ssa(this, 1)), h.const(1)),
        h.assign(h.deref_ssa(h.add(h.var_ssa(this, 1), h.const_ptr(0x20))), h.const(1)),
    ], ssa=True)
    members, _ = _members(co, func, this)
    assert [(m["offset"], m["op"]) for m in members] == [(0, OP_STORE), (0x20, OP_STORE)]


def test_untyped_this_array_index_is_scaled_by_the_element_size():
    co, func, this, h = _untyped("CUntyped", "int64_t*")
    h.install([h.assign(h.array_index(h.var(this), h.const(3), size=8), h.const(0))])
    members, _ = _members(co, func, this)
    assert [(m["offset"], m["op"]) for m in members] == [(24, OP_STORE)]


@pytest.mark.parametrize("build", [
    lambda h, this, other: h.deref(h.add(h.var(other), h.const(8))),          # another variable
    lambda h, this, other: h.deref(h.add(h.var(this), h.var(other))),         # non-constant offset
    lambda h, this, other: h.deref(h.add(h.var(this), h.const(-8))),          # negative offset
    lambda h, this, other: h.array_index(h.var(this), h.var(other)),          # non-constant index
    lambda h, this, other: h.array_index(h.var(this), h.const(1), size=0),    # unknown element size
    lambda h, this, other: h.deref(h.deref(h.var(other))),                    # unrelated pointer
])
def test_untyped_forms_that_are_not_this_members_are_ignored(build):
    co, func, this, h = _untyped("CUntyped")
    other = func.add_variable("other", bn.Type.int(8))
    h.install([h.assign(build(h, this, other), h.const(0))])
    members, _ = _members(co, func, this)
    assert members == []


def test_address_of_an_untyped_member_is_not_a_load():
    co, func, this, h = _untyped("CUntyped")
    co.lock("memset", 0x9010)
    h.install([h.call(h.const_ptr(0x9010), [h.address_of(h.array_index(h.var(this), h.const(2))), h.const(0)])])
    members, _ = _members(co, func, this)
    assert members == []


def test_only_coclass_walks_only_that_coclass(monkeypatch):
    # Regression: the per-function command re-walked every function in the view.
    co = Coclass("CSample", threading="Both")
    func, this, h = co.method("Inc")
    h.install([h.assign(h.deref_field(h.var(this), 8), h.const(1))])
    other_type = bn.Type(bn.TypeClass.PointerTypeClass, 8, "COther*")
    other, other_this, h2 = co.method("OtherInc", this_type=other_type)
    h2.install([h2.assign(h2.deref_field(h2.var(other_this), 8), h2.const(1))])
    walked = []
    real = adapter.method_members

    def spy(bv, f, identity):
        walked.append(f)
        return real(bv, f, identity)

    monkeypatch.setattr(adapter, "method_members", spy)
    reports = adapter.analyze_view(co.bv, "Both", only_coclass="CSample")
    assert [r.coclass for r in reports] == ["CSample"]
    assert walked == [func]


def test_progress_is_reported_during_the_scan():
    co = Coclass("CSample")
    func, this, h = co.method("M")
    h.install([h.assign(h.deref_field(h.var(this), 8), h.const(1))])
    seen = []
    adapter.analyze_view(co.bv, "Both", progress=lambda done, total: seen.append((done, total)))
    assert seen == [(0, 1)]


def test_a_failing_progress_callback_does_not_break_the_scan():
    co = Coclass("CSample")
    func, this, h = co.method("M")
    h.install([h.assign(h.deref_field(h.var(this), 8), h.const(1))])

    def boom(done, total):
        raise RuntimeError("progress")

    assert adapter.analyze_view(co.bv, "Both", progress=boom)
