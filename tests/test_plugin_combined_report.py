"""The combined multi-coclass report: ordering and the summary of quiet coclasses."""

from __future__ import annotations

from dataclasses import replace

from com_mta_race import plugin
from com_mta_race.core.report import analyze


def _report(name, model="Both", members=None, warnings=()):
    members = members if members is not None else []
    report = analyze({"coclass": name, "threading_model": model, "methods": [{"name": "M", "members": members}]})
    return replace(report, warnings=report.warnings + tuple(warnings)) if warnings else report


STORE = [{"offset": 8, "op": "store"}]
READ_THEN_LOCKED_STORE = [{"offset": 8, "op": "load"}, {"offset": 8, "op": "store", "dominated_by_lock": True}]


def test_coclasses_with_more_high_severity_pairs_come_first():
    few = analyze({"coclass": "CFew", "threading_model": "Both",
                   "methods": [{"name": "A", "members": STORE}]})
    many = analyze({"coclass": "CMany", "threading_model": "Both",
                    "methods": [{"name": "A", "members": STORE}, {"name": "B", "members": STORE}]})
    text = plugin._combined_report([few, many], "whole view")
    assert text.index("races: CMany") < text.index("races: CFew")


def test_quiet_coclasses_are_listed_in_one_summary_line():
    racy = _report("CRacy", members=STORE)
    quiet_a = _report("CQuietA", members=READ_THEN_LOCKED_STORE)
    quiet_b = _report("CQuietB", members=READ_THEN_LOCKED_STORE)
    text = plugin._combined_report([quiet_a, racy, quiet_b], "whole view")
    assert "Analysed 3 coclass(es); 1 have racing method pairs." in text
    assert "## Coclasses without racing pairs (2)" in text
    assert "`CQuietA`, `CQuietB`" in text
    assert "races: CQuietA" not in text and "races: CRacy" in text


def test_a_quiet_coclass_with_notes_keeps_its_full_section():
    noted = _report("CNoted", members=READ_THEN_LOCKED_STORE, warnings=("Big: member accesses capped at 8192",))
    text = plugin._combined_report([noted], "whole view")
    assert "races: CNoted" in text and "member accesses capped at 8192" in text
    assert "Coclasses without racing pairs" not in text


def test_a_serialised_coclass_with_noted_rmw_keeps_its_full_section():
    rmw = [{"offset": 8, "op": "load"}, {"offset": 8, "op": "store"}]
    serial = _report("CSerial", model="Apartment", members=rmw)
    assert serial.rmw and not serial.pairs
    text = plugin._combined_report([serial], "whole view")
    assert "races: CSerial" in text and "Unsynchronised read-modify-writes noted" in text


def test_a_serialised_coclass_without_findings_is_summarised():
    serial = _report("CSerial", model="Apartment", members=STORE)
    text = plugin._combined_report([serial], "whole view", note="cancelled")
    assert "**Note:** cancelled" in text
    assert "## Coclasses without racing pairs (1)" in text and "races: CSerial" not in text


def test_quiet_coclasses_carry_their_threading_model_and_verdict():
    # Regression: the quiet summary was a bare list of names, dropping the
    # ThreadingModel and the reason no pair was reported.
    both = _report("CBoth", members=READ_THEN_LOCKED_STORE)
    serial = _report("CSerial", model="Apartment", members=STORE)
    text = plugin._combined_report([both, serial], "whole view")
    assert "- ThreadingModel `Both`, MTA-concurrent, every conflicting member write is synchronised: `CBoth`" in text
    assert "- ThreadingModel `Apartment`, single-threaded apartment that COM serialises: `CSerial`" in text


def test_a_quiet_coclass_without_a_registered_model_names_that():
    text = plugin._combined_report([_report("CNone", model="", members=STORE)], "whole view")
    assert "ThreadingModel `(none registered)`" in text


def test_the_single_coclass_command_shows_the_full_report_of_a_quiet_coclass():
    # Regression: Find MTA Races for This Coclass showed only the coclass name
    # when it had no racing pairs.
    import binaryninja as bn
    from ilbuild import Coclass

    bn.set_ui_enabled(True)
    bn.queue_answers("get_choice_input", 0)  # choose "Both"
    co = Coclass("CQuiet")
    func, this, h = co.method("Read")
    h.install([h.ret(h.deref_field(h.var(this), 8))])  # a read only: nothing races
    plugin.cmd_scan_function(co.bv, func)
    text = bn.markdown_reports[0][1]
    assert "ThreadingModel: `Both`" in text and "Methods analysed: 1" in text
    assert "No racing method pairs found" in text
    assert "Coclasses without racing pairs" not in text


def test_full_report_flag_keeps_every_section():
    quiet = _report("CQuiet", members=READ_THEN_LOCKED_STORE)
    text = plugin._combined_report([quiet], "coclass CQuiet", full=True)
    assert "races: CQuiet" in text and "Coclasses without racing pairs" not in text


def test_the_function_cap_note_is_shown_when_no_coclass_is_found(monkeypatch):
    # Regression: the MAX_FUNCTIONS note was only attached to coclass reports, so
    # a view whose scanned functions held no coclass reported nothing about it.
    import binaryninja as bn
    from ilbuild import Coclass

    from com_mta_race import bn_adapter as adapter

    bn.set_ui_enabled(False)
    monkeypatch.setattr(adapter, "MAX_FUNCTIONS", 1)
    co = Coclass("CSample")
    co.bv.add_function(0x1000, name="main")
    func, this, h = co.method("Set")
    h.install([h.assign(h.deref_field(h.var(this), 8), h.const(1))])
    assert plugin.cmd_scan_view(co.bv) == []
    assert bn.logs("info", "No candidate coclasses found")
    assert bn.logs("info", "Note: scanned 1 of at least 2 functions")


def test_the_function_cap_note_is_shown_once_in_the_combined_report(monkeypatch):
    import binaryninja as bn
    from ilbuild import Coclass

    from com_mta_race import bn_adapter as adapter

    bn.set_ui_enabled(True)
    bn.queue_answers("get_choice_input", 0)
    monkeypatch.setattr(adapter, "MAX_FUNCTIONS", 1)
    co = Coclass("CSample")
    func, this, h = co.method("Set")
    h.install([h.assign(h.deref_field(h.var(this), 8), h.const(1))])
    co.method("Unscanned")
    reports = plugin.cmd_scan_view(co.bv)
    assert reports and not any("scanned 1 of at least" in w for w in reports[0].warnings)
    text = bn.markdown_reports[0][1]
    assert text.count("scanned 1 of at least 2 functions") == 1
    assert "**Note:** scanned 1 of at least 2 functions" in text


def test_analyze_view_without_a_notes_list_still_attaches_the_view_note(monkeypatch):
    from ilbuild import Coclass

    from com_mta_race import bn_adapter as adapter

    monkeypatch.setattr(adapter, "MAX_FUNCTIONS", 1)
    co = Coclass("CSample")
    func, this, h = co.method("Set")
    h.install([h.assign(h.deref_field(h.var(this), 8), h.const(1))])
    co.method("Unscanned")
    notes = []
    reports = adapter.analyze_view(co.bv, "Both", view_notes=notes)
    assert notes == ["scanned 1 of at least 2 functions; the rest were not analysed"]
    assert not any("scanned" in w for w in reports[0].warnings)
    assert any("scanned" in w for w in adapter.analyze_view(co.bv, "Both")[0].warnings)
