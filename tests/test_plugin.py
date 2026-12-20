from __future__ import annotations

import binaryninja as bn
import pytest
from ilbuild import Coclass

from com_mta_race import plugin


def _racy_view():
    co = Coclass("CSample", threading="Both")
    func, this, h = co.method("Increment")
    h.install([h.assign(h.deref_field(h.var(this), 8), h.add(h.deref_field(h.var(this), 8), h.const(1)))])
    func2, this2, h2 = co.method("Reset")
    h2.install([h2.assign(h2.deref_field(h2.var(this2), 8), h2.const(0))])
    return co, func


def test_scan_view_without_ui_logs_the_report():
    bn.set_ui_enabled(False)
    co, _ = _racy_view()
    reports = plugin.cmd_scan_view(co.bv)
    assert reports and reports[0].coclass == "CSample"
    assert bn.logs("info", "racing method pair")


def test_scan_view_with_ui_shows_a_markdown_report():
    bn.set_ui_enabled(True)
    bn.queue_answers("get_choice_input", 0)  # choose "Both"
    co, _ = _racy_view()
    plugin.cmd_scan_view(co.bv)
    assert bn.markdown_reports and "CFoo" not in bn.markdown_reports[0][1]
    assert "CSample" in bn.markdown_reports[0][1]


def test_scan_view_cancelled_prompt_returns_none():
    bn.set_ui_enabled(True)
    bn.queue_answers("get_choice_input", None)  # cancel
    co, _ = _racy_view()
    assert plugin.cmd_scan_view(co.bv) is None


def test_scan_view_no_coclasses_reports_a_message():
    bn.set_ui_enabled(False)
    bv = bn.FakeBinaryView("empty.dll")
    bv.add_function(0x1000, name="main")
    assert plugin.cmd_scan_view(bv) == []
    assert bn.logs("info", "No candidate coclasses")


def test_scan_function_analyses_the_right_coclass():
    bn.set_ui_enabled(False)
    co, func = _racy_view()
    reports = plugin.cmd_scan_function(co.bv, func)
    assert reports and all(r.coclass == "CSample" for r in reports)
    assert any(pair.offset == 8 for r in reports for pair in r.pairs)


def test_scan_function_on_a_non_method_reports_a_message():
    bn.set_ui_enabled(False)
    bv = bn.FakeBinaryView("x.dll")
    helper = bv.add_function(0x1000, name="helper")
    assert plugin.cmd_scan_function(bv, helper) is None
    assert bn.logs("info", "does not take a this pointer")


def test_assumed_model_setting_defaults_to_both():
    assert plugin._model_default() == "Both"


def test_choose_model_uses_setting_without_ui():
    bn.set_ui_enabled(False)
    assert plugin._choose_model() == "Both"


def test_choose_model_out_of_range_falls_back(monkeypatch):
    bn.set_ui_enabled(True)
    bn.queue_answers("get_choice_input", 99)
    assert plugin._choose_model() == "Both"


def test_command_wrapper_reports_failures(monkeypatch):
    bn.set_ui_enabled(False)
    co, _ = _racy_view()

    def boom(_bv):
        raise RuntimeError("kaboom")

    wrapped = plugin._guarded("Scan", boom)
    assert wrapped(co.bv) is None
    assert bn.logs("error", "failed unexpectedly")


def test_valid_guards():
    assert plugin._valid_view(object()) is True
    assert plugin._valid_view(None) is False
    func = bn.FakeBinaryView("x").add_function(0x1000, name="f")
    assert plugin._valid_function(object(), func) is True
    assert plugin._valid_function(None, func) is False
    assert plugin._valid_function(object(), object()) is False
