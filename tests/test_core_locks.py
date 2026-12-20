from __future__ import annotations

import pytest

from com_mta_race.core.locks import (
    ATOMIC,
    CRITICAL_SECTION,
    SRW_LOCK,
    WAIT,
    classify_lock,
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
