"""Decide whether a member access is protected against concurrent access.

This is the single place that interprets the lock evidence attached to a
:class:`~.model.MemberAccess`.  A write is protected when either:

* it is carried out by an interlocked (lock-free atomic) operation
  (``access.atomic``), which is race-safe on its own, or
* a recognised synchronisation primitive dominates it on its path
  (``access.dominated_by_lock``).

A dominating call that is not a recognised primitive does not count: a method
that happens to call some unrelated function around a write is still racing.
When the caller names the dominating primitive (``access.lock``), it is
classified; an unrecognised name is reported but, conservatively, still trusted
as a lock when ``dominated_by_lock`` is set (the caller resolved the dominance,
this module only categorises the name).

The recognised families follow the documented Win32 and CRT synchronisation
APIs (critical sections, slim reader/writer locks, the wait functions, and the
interlocked intrinsics).
"""

from __future__ import annotations

from .model import MemberAccess

__all__ = (
    "ATOMIC",
    "CRITICAL_SECTION",
    "SRW_LOCK",
    "WAIT",
    "classify_lock",
    "is_protected",
    "lock_category",
)

CRITICAL_SECTION = "critical_section"
SRW_LOCK = "srw_lock"
WAIT = "wait"
ATOMIC = "atomic"

#: Substring markers (lower-cased) that name a recognised primitive, by category.
_MARKERS = (
    (CRITICAL_SECTION, ("entercriticalsection", "tryentercriticalsection", "criticalsection")),
    (SRW_LOCK, ("acquiresrwlock", "tryacquiresrwlock", "srwlock")),
    (WAIT, ("waitforsingleobject", "waitformultipleobjects", "waitforsingleobjectex",
            "waitformultipleobjectsex", "acquiresemaphore", "waitonaddress")),
    (ATOMIC, ("interlocked",)),
)


def classify_lock(name: str) -> str:
    """The category of a synchronisation primitive by name, or ``""`` when unrecognised.

    The match is a case-insensitive substring test, so decorated names
    (``__imp_EnterCriticalSection``, ``RtlAcquireSRWLockExclusive``) still
    classify.
    """
    if not isinstance(name, str) or not name:
        return ""
    lowered = name.lower()
    for category, markers in _MARKERS:
        if any(marker in lowered for marker in markers):
            return category
    return ""


def lock_category(access: MemberAccess) -> str:
    """The lock category that applies to ``access``: an interlocked atomic, or its named lock."""
    if access.atomic:
        return ATOMIC
    return classify_lock(access.lock)


def is_protected(access: MemberAccess) -> bool:
    """True when ``access`` is safe against concurrent access.

    An interlocked atomic is always protected.  Otherwise the access is
    protected when a lock dominates it: when the dominating primitive is named,
    it must classify as a recognised lock; when it is unnamed, the caller's
    ``dominated_by_lock`` decision is trusted.
    """
    if access.atomic:
        return True
    if not access.dominated_by_lock:
        return False
    if access.lock:
        return classify_lock(access.lock) != ""
    return True
