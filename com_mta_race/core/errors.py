"""Exceptions the core raises on purpose."""

from __future__ import annotations

__all__ = ("ComMtaRaceError", "ParseError")


class ComMtaRaceError(Exception):
    """Base class of every error this plugin's core raises on purpose."""


class ParseError(ComMtaRaceError, ValueError):
    """Malformed analysis input handed to the core.

    The normaliser raises only this type for bad input (a payload that is not a
    mapping, a methods field that is not a list, a threading model that is not a
    string).  It never lets a ``KeyError``, ``IndexError``, ``AttributeError``,
    ``TypeError`` from a bad field, ``RecursionError`` or ``MemoryError`` reach a
    caller.
    """
