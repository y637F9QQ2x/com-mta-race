from __future__ import annotations

import pytest

from com_mta_race.core.locks import (
    ATOMIC,
    CRITICAL_SECTION,
    SRW_LOCK,
    WAIT,
    classify_lock,
    is_acquiring_lock,
    is_protected,
    lock_category,
)
from com_mta_race.core.model import OP_STORE, MemberAccess


@pytest.mark.parametrize(
    "name, category",
    [
        ("EnterCriticalSection", CRITICAL_SECTION),
        ("__imp_LeaveCriticalSection", CRITICAL_SECTION),
        ("RtlAcquireSRWLockExclusive", SRW_LOCK),
        ("WaitForSingleObject", WAIT),
        ("WaitForMultipleObjectsEx", WAIT),
        ("_InterlockedIncrement", ATOMIC),
        ("memcpy", ""),
        ("", ""),
    ],
)
def test_classify_lock(name, category):
    assert classify_lock(name) == category


def test_classify_lock_non_string():
    assert classify_lock(None) == ""  # type: ignore[arg-type]


def test_lock_category_prefers_atomic_flag():
    atomic = MemberAccess(0, OP_STORE, atomic=True)
    assert lock_category(atomic) == ATOMIC
    named = MemberAccess(0, OP_STORE, dominated_by_lock=True, lock="EnterCriticalSection")
    assert lock_category(named) == CRITICAL_SECTION
    plain = MemberAccess(0, OP_STORE)
    assert lock_category(plain) == ""


def test_is_protected_atomic():
    assert is_protected(MemberAccess(0, OP_STORE, atomic=True)) is True


def test_is_protected_unlocked():
    assert is_protected(MemberAccess(0, OP_STORE)) is False


def test_is_protected_dominating_unnamed_lock_is_trusted():
    assert is_protected(MemberAccess(0, OP_STORE, dominated_by_lock=True)) is True


def test_is_protected_named_recognised_lock():
    assert is_protected(MemberAccess(0, OP_STORE, dominated_by_lock=True, lock="AcquireSRWLockExclusive")) is True


def test_is_protected_named_unrecognised_lock_does_not_count():
    assert is_protected(MemberAccess(0, OP_STORE, dominated_by_lock=True, lock="SomeHelper")) is False


@pytest.mark.parametrize("name", [
    "LeaveCriticalSection", "__imp_LeaveCriticalSection", "InitializeCriticalSection",
    "InitializeCriticalSectionEx", "InitializeCriticalSectionAndSpinCount", "DeleteCriticalSection",
    "ReleaseSRWLockExclusive", "ReleaseSRWLockShared", "InitializeSRWLock",
    "AcquireSRWLockShared", "TryAcquireSRWLockShared", "RtlAcquireSRWLockShared",
    "_InterlockedIncrement", "InterlockedExchange",
])
def test_non_acquiring_named_lock_does_not_protect_a_store(name):
    # Regression: release/init/delete calls, shared-mode SRW and interlocked
    # names used to count as a dominating lock by substring.
    access = MemberAccess(0, OP_STORE, dominated_by_lock=True, lock=name)
    assert is_acquiring_lock(name) is False
    assert is_protected(access) is False


@pytest.mark.parametrize("name", [
    "EnterCriticalSection", "TryEnterCriticalSection", "__imp_EnterCriticalSection", "RtlEnterCriticalSection",
    "AcquireSRWLockExclusive", "TryAcquireSRWLockExclusive", "RtlAcquireSRWLockExclusive",
    "WaitForSingleObject", "WaitForMultipleObjectsEx",
])
def test_acquiring_named_lock_protects_a_store(name):
    assert is_acquiring_lock(name) is True
    assert is_protected(MemberAccess(0, OP_STORE, dominated_by_lock=True, lock=name)) is True


def test_is_acquiring_lock_rejects_non_strings_and_empty():
    assert is_acquiring_lock("") is False
    assert is_acquiring_lock(None) is False  # type: ignore[arg-type]
    assert is_acquiring_lock("CriticalSectionHelper") is False
