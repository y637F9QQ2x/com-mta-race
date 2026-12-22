"""Plain, validated data the core composes over.

The adapter turns Binary Ninja analysis (a coclass's methods and the member
loads and stores of each, plus whether a lock dominates each access) into these
objects through :mod:`.normalize`; every other core module reads only the
classes here, so the whole pipeline runs, and is tested, without Binary Ninja.

An access is one touch of a ``this + offset`` member inside a method: a
``load`` (a read) or a ``store`` (a write).  ``dominated_by_lock`` says whether
a synchronisation primitive dominates the access on its path (the caller
decides this; :mod:`.locks` interprets it together with ``lock`` and
``atomic``).  ``seq`` is the access order within the method, which
:mod:`.rmw` reads to tell a read-then-write apart from a write-then-read.

Each class validates its fields on construction: a wrong type raises
``TypeError`` and an out-of-range value raises ``ValueError``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

__all__ = (
    "MAX_ADDRESS",
    "MAX_MEMBERS_PER_METHOD",
    "MAX_METHODS",
    "MAX_NAME_LENGTH",
    "MAX_OFFSET",
    "MAX_SEQ",
    "OP_LOAD",
    "OP_STORE",
    "OPS",
    "Coclass",
    "MemberAccess",
    "Method",
    "is_address",
    "is_int",
    "is_name",
    "is_offset",
)

OP_LOAD = "load"
"""A read of a ``this + offset`` member."""
OP_STORE = "store"
"""A write to a ``this + offset`` member."""
OPS: Tuple[str, ...] = (OP_LOAD, OP_STORE)

MAX_OFFSET = (1 << 64) - 1
"""Largest member offset accepted (a 64-bit object is already implausible, but bounded)."""
MAX_ADDRESS = (1 << 64) - 1
"""Largest instruction address accepted for an access."""
MAX_SEQ = (1 << 32) - 1
"""Largest access-order index accepted."""
MAX_NAME_LENGTH = 1024
"""Longest method or coclass name accepted."""
MAX_METHODS = 4096
"""Most methods kept for one coclass (more are dropped with an 'at least N' note)."""
MAX_MEMBERS_PER_METHOD = 8192
"""Most member accesses kept for one method (more are dropped with an 'at least N' note)."""


def is_int(value: object) -> bool:
    """True for an ``int`` that is not a ``bool``."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_offset(value: object) -> bool:
    """True for a member offset: an integer from 0 to :data:`MAX_OFFSET`."""
    return is_int(value) and 0 <= value <= MAX_OFFSET  # type: ignore[operator]


def is_address(value: object) -> bool:
    """True for an instruction address: an integer from 0 to :data:`MAX_ADDRESS`."""
    return is_int(value) and 0 <= value <= MAX_ADDRESS  # type: ignore[operator]


def is_name(value: object) -> bool:
    """True for a single-line name of 1 to :data:`MAX_NAME_LENGTH` characters."""
    return (
        isinstance(value, str)
        and 0 < len(value) <= MAX_NAME_LENGTH
        and not any(ch in value for ch in "\x00\r\n")
    )


@dataclass(frozen=True)
class MemberAccess:
    """One load or store of a ``this + offset`` member inside a method.

    ``lock`` is the name of the synchronisation primitive the caller found to
    dominate the access (``""`` when none or unknown); ``atomic`` marks an
    access carried out by an interlocked (lock-free atomic) operation, which is
    race-safe on its own.  ``address`` is the optional address of the
    instruction that makes the access (None when unknown), so a report can point
    at the racing store.
    """

    offset: int
    op: str
    dominated_by_lock: bool = False
    lock: str = ""
    atomic: bool = False
    seq: int = 0
    address: Optional[int] = None

    def __post_init__(self) -> None:
        if not is_offset(self.offset):
            raise ValueError(f"offset must be an integer from 0 to {MAX_OFFSET}")
        if self.op not in OPS:
            raise ValueError(f"op must be one of {', '.join(OPS)}")
        if not isinstance(self.dominated_by_lock, bool):
            raise TypeError("dominated_by_lock must be a bool")
        if not isinstance(self.atomic, bool):
            raise TypeError("atomic must be a bool")
        if not isinstance(self.lock, str) or len(self.lock) > MAX_NAME_LENGTH:
            raise ValueError(f"lock must be a str of at most {MAX_NAME_LENGTH} characters")
        if not is_int(self.seq) or not 0 <= self.seq <= MAX_SEQ:
            raise ValueError(f"seq must be an integer from 0 to {MAX_SEQ}")
        if self.address is not None and not is_address(self.address):
            raise ValueError(f"address must be None or an integer from 0 to {MAX_ADDRESS}")

    @property
    def is_store(self) -> bool:
        return self.op == OP_STORE

    @property
    def is_load(self) -> bool:
        return self.op == OP_LOAD


@dataclass(frozen=True)
class Method:
    """A COM interface method and the member accesses it makes on ``this``."""

    name: str
    accesses: Tuple[MemberAccess, ...] = ()

    def __post_init__(self) -> None:
        if not is_name(self.name):
            raise ValueError("name must be a single-line, non-empty name")
        if not isinstance(self.accesses, tuple):
            raise TypeError("accesses must be a tuple")
        for item in self.accesses:
            if not isinstance(item, MemberAccess):
                raise TypeError("accesses must be MemberAccess values")

    @property
    def offsets(self) -> frozenset:
        """Every ``this + offset`` the method touches."""
        return frozenset(access.offset for access in self.accesses)


@dataclass(frozen=True)
class Coclass:
    """A COM coclass: its registered threading model and its methods."""

    name: str
    threading_model: str = ""
    methods: Tuple[Method, ...] = ()
    dropped_methods: int = 0
    """Methods dropped at :data:`MAX_METHODS` (0 when none were)."""

    def __post_init__(self) -> None:
        if not is_name(self.name):
            raise ValueError("name must be a single-line, non-empty name")
        if not isinstance(self.threading_model, str) or len(self.threading_model) > MAX_NAME_LENGTH:
            raise ValueError("threading_model must be a str")
        if not isinstance(self.methods, tuple):
            raise TypeError("methods must be a tuple")
        for item in self.methods:
            if not isinstance(item, Method):
                raise TypeError("methods must be Method values")
        if not is_int(self.dropped_methods) or self.dropped_methods < 0:
            raise ValueError("dropped_methods must be a non-negative integer")
