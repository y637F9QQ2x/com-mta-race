from __future__ import annotations

import pytest

from com_mta_race.core.errors import ParseError
from com_mta_race.core.report import analyze


def _racy_payload(threading="Both"):
    return {
        "coclass": "CFoo",
        "threading_model": threading,
        "methods": [
            {"name": "Inc", "members": [
                {"offset": 8, "op": "load", "seq": 0},
                {"offset": 8, "op": "store", "seq": 1},
            ]},
            {"name": "Reset", "members": [
                {"offset": 8, "op": "store", "seq": 0},
            ]},
        ],
    }


def test_analyze_racy_coclass():
    report = analyze(_racy_payload())
    assert report.coclass == "CFoo"
    assert report.apartment.concurrent is True
    assert report.method_count == 2 and report.member_count == 3
    assert report.race_count >= 1 and report.high_severity >= 1
    assert len(report.rmw) == 1 and report.rmw[0].offset == 8


def test_rows_shape():
    rows = analyze(_racy_payload()).rows()
    assert rows and set(rows[0]) == {
        "coclass", "method_a", "method_b", "offset", "reflexive", "severity",
        "access_kind", "read_modify_write", "rationale",
    }


def test_markdown_and_plaintext_render():
    report = analyze(_racy_payload())
    md = report.markdown()
    assert md.startswith("# COM MTA shared-state races: CFoo")
    assert "Racing method pairs" in md and "this+0x8" in md
    text = report.plaintext()
    assert "CFoo" in text and "racing method pair" in text


def test_serialised_coclass_reports_no_race_but_notes_rmw():
    report = analyze(_racy_payload("Apartment"))
    assert report.apartment.concurrent is False
    assert report.pairs == ()
    assert len(report.rmw) == 1
    md = report.markdown()
    assert "serialises" in md.lower() or "serialised" in md.lower()
    assert "informational" in md.lower()
    assert "not MTA-concurrent" in report.summary_line()


def test_concurrent_but_clean_coclass():
    payload = {
        "coclass": "Clean",
        "threading_model": "Free",
        "methods": [{"name": "Get", "members": [{"offset": 8, "op": "load"}]}],
    }
    report = analyze(payload)
    assert report.pairs == ()
    assert "No racing method pairs" in report.markdown()


def test_warnings_from_normalisation_reach_the_report():
    report = analyze({"threading_model": "Both", "methods": ["bad", {"name": "M", "members": []}]})
    assert any("not a mapping" in w for w in report.warnings)
    assert "## Notes" in report.markdown()


def test_bad_payload_raises_parse_error():
    with pytest.raises(ParseError):
        analyze(42)


def test_empty_coclass():
    report = analyze({"coclass": "Empty", "threading_model": "Both", "methods": []})
    assert report.method_count == 0 and report.pairs == ()
    assert report.rows() == []
