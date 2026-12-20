"""Interpret a coclass's registered ThreadingModel into an MTA-concurrency decision.

A COM coclass declares how its in-process server may be entered.  Only objects
that COM lets run on several multithreaded-apartment (MTA) threads at once can
suffer a data race on their shared ``this`` state; objects confined to a
single-threaded apartment (STA) are serialised by COM, so an unsynchronised
member access in them is not an MTA race.

The registered ThreadingModel string (from the ``InprocServer32`` registration
or the component manifest) maps as follows (per the documented in-process
server threading rules):

* ``Both``, ``Free``, ``Neutral`` -> can run on MTA threads concurrently.
* ``Apartment``, ``Single``, ``Main`` (and an empty/absent model, which means
  the legacy single-threaded default) -> serialised, not MTA-concurrent.
* anything unrecognised -> treated as concurrent, and flagged, so the analysis
  errs toward reporting rather than hiding a real race.

This module reasons only about the model string; the race finding itself is in
:mod:`.pairs`.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ("Apartment", "CONCURRENT_MODELS", "SERIAL_MODELS", "classify_threading_model")

CONCURRENT_MODELS = ("both", "free", "neutral")
"""Lower-cased ThreadingModel values whose objects can run concurrently in the MTA."""
SERIAL_MODELS = ("apartment", "single", "main", "sta")
"""Lower-cased ThreadingModel values COM serialises (single-threaded apartment)."""


@dataclass(frozen=True)
class Apartment:
    """The MTA-concurrency decision for one coclass.

    ``concurrent`` is True when the model lets the object run on several MTA
    threads at once (so a shared-state race is possible).  ``recognized`` is
    False for an unknown model string, which is treated as concurrent but
    flagged in ``rationale``.
    """

    model: str
    normalized: str
    concurrent: bool
    recognized: bool
    rationale: str


def classify_threading_model(model: str) -> Apartment:
    """Classify a registered ThreadingModel string into an :class:`Apartment`."""
    raw = model if isinstance(model, str) else ""
    normalized = raw.strip().lower()
    if normalized in CONCURRENT_MODELS:
        return Apartment(
            raw,
            normalized,
            concurrent=True,
            recognized=True,
            rationale=f"ThreadingModel {raw.strip()!r} lets instances run on MTA threads concurrently",
        )
    if normalized in SERIAL_MODELS:
        return Apartment(
            raw,
            normalized,
            concurrent=False,
            recognized=True,
            rationale=f"ThreadingModel {raw.strip()!r} confines instances to a single-threaded apartment, "
            "which COM serialises",
        )
    if normalized == "":
        return Apartment(
            raw,
            "",
            concurrent=False,
            recognized=True,
            rationale="no ThreadingModel registered: the legacy single-threaded default, which COM serialises",
        )
    return Apartment(
        raw,
        normalized,
        concurrent=True,
        recognized=False,
        rationale=f"unrecognised ThreadingModel {raw.strip()!r}: treated as MTA-concurrent so a race is not hidden",
    )
