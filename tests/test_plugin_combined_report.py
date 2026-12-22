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
