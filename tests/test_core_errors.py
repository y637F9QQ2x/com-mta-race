from __future__ import annotations

from com_mta_race.core.errors import ComMtaRaceError, ParseError


def test_parse_error_is_a_com_mta_race_error_and_value_error():
    error = ParseError("bad")
    assert isinstance(error, ComMtaRaceError)
    assert isinstance(error, ValueError)
    assert str(error) == "bad"


def test_base_error_is_an_exception():
    assert issubclass(ComMtaRaceError, Exception)
    assert not issubclass(ComMtaRaceError, ValueError)
