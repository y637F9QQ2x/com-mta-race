"""Decide whether a member access is protected against concurrent access.

This is the single place that interprets the lock evidence attached to a
:class:`~.model.MemberAccess`.  A write is protected when either:

* it is carried out by an interlocked (lock-free atomic) operation
  (``access.atomic``), which is race-safe on its own, or
* a recognised synchronisation primitive dominates it on its path
  (``access.dominated_by_lock``).

A dominating call that is not a recognised primitive does not count: a method
that happens to call some unrelated function around a write is still racing.
When the caller names the dominating primitive (``access.lock``), the name
must be an acquiring call that gives mutual exclusion (:func:`is_acquiring_lock`):
entering a critical section, taking a slim reader/writer lock in exclusive mode,
or one of the wait functions.  A release, initialise or delete call, a shared
(reader) SRW acquisition, an interlocked intrinsic and an unrecognised name do
not protect a write.  When the name is empty, the caller's
``dominated_by_lock`` decision is trusted.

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
    "is_acquiring_lock",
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


#: Lower-cased substrings of the acquiring calls that give mutual exclusion, by category.
_ACQUIRE_MARKERS = (
    (CRITICAL_SECTION, ("entercriticalsection",)),  # also TryEnterCriticalSection
    (SRW_LOCK, ("acquiresrwlockexclusive",)),  # also TryAcquireSRWLockExclusive
)
#: Lower-cased substrings that mark a call as not taking a lock at all.
_NOT_ACQUIRE = ("leave", "release", "initialize", "delete", "shared")


def is_acquiring_lock(name: str) -> bool:
    """True when ``name`` is a call that acquires a mutually exclusive lock.

    Accepts ``(Try)EnterCriticalSection``, ``(Try)AcquireSRWLockExclusive`` and
    the wait functions (decorated forms included); rejects release, initialise
    and delete calls, shared-mode SRW acquisition, interlocked intrinsics and
    unrecognised names.
    """
    category = classify_lock(name)
    if category == WAIT:
        return True
    if category not in (CRITICAL_SECTION, SRW_LOCK):
        return False
    lowered = name.lower()
    if any(marker in lowered for marker in _NOT_ACQUIRE):
        return False
    return any(marker in lowered for marker in dict(_ACQUIRE_MARKERS)[category])


def lock_category(access: MemberAccess) -> str:
    """The lock category that applies to ``access``: an interlocked atomic, or its named lock."""
    if access.atomic:
        return ATOMIC
    return classify_lock(access.lock)


def is_protected(access: MemberAccess) -> bool:
    """True when ``access`` is safe against concurrent access.

    An interlocked atomic is always protected.  Otherwise the access is
    protected when a lock dominates it: when the dominating primitive is named,
    it must be an acquiring, mutually exclusive call (:func:`is_acquiring_lock`);
    when it is unnamed, the caller's ``dominated_by_lock`` decision is trusted.
    """
    if access.atomic:
        return True
    if not access.dominated_by_lock:
        return False
    if access.lock:
        return is_acquiring_lock(access.lock)
    return True
