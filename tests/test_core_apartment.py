from __future__ import annotations

import pytest

from com_mta_race.core.apartment import classify_threading_model


@pytest.mark.parametrize("model", ["Both", "both", " Free ", "neutral", "NEUTRAL"])
def test_concurrent_models(model):
    apartment = classify_threading_model(model)
    assert apartment.concurrent is True and apartment.recognized is True
    assert "concurrent" in apartment.rationale.lower() or "mta" in apartment.rationale.lower()


@pytest.mark.parametrize("model", ["Apartment", "single", "Main", "STA"])
def test_serial_models(model):
    apartment = classify_threading_model(model)
    assert apartment.concurrent is False and apartment.recognized is True


def test_empty_model_is_legacy_single_threaded():
    apartment = classify_threading_model("")
    assert apartment.concurrent is False and apartment.recognized is True
    assert "legacy" in apartment.rationale.lower()


def test_unknown_model_is_concurrent_but_flagged():
    apartment = classify_threading_model("FancyModel")
    assert apartment.concurrent is True and apartment.recognized is False
    assert "unrecognised" in apartment.rationale.lower()


def test_non_string_is_treated_as_empty():
    apartment = classify_threading_model(None)  # type: ignore[arg-type]
    assert apartment.concurrent is False and apartment.recognized is True
    assert apartment.normalized == ""
