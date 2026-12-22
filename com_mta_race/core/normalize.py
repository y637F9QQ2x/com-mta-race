"""Turn an untrusted analysis payload into a validated :class:`~.model.Coclass`.

The payload is the ``bn_analysis`` data the caller supplies (the research
workflow's Binary Ninja MCP, or the plugin's own adapter):

.. code-block:: python

    {
      "coclass": "CSomeObject",            # optional display name
      "threading_model": "Both",           # the registered ThreadingModel string
      "methods": [
        {
          "name": "Method1",
          "members": [
            {"offset": 8, "op": "load", "dominated_by_lock": False},
            {"offset": 8, "op": "store", "dominated_by_lock": False,
             "lock": "", "atomic": False, "seq": 1, "address": 0x180001234},
          ],
        },
      ],
    }

The normaliser is deliberate about what is fatal and what is tolerated.  A
payload that is not a mapping, a ``methods`` that is not a list, or a
``threading_model`` that is not a string raises :class:`ParseError`: those are
the caller using the tool wrongly.  A single malformed method or member is
skipped rather than failing the whole analysis, because real exported data has
gaps.  Work is bounded by what is *examined*, not by what is kept: at most
:data:`~.model.MAX_METHODS` method entries and
:data:`~.model.MAX_MEMBERS_PER_METHOD` member entries per method are read,
whatever their contents, so neither an oversized nor an all-invalid list can
drive unbounded iteration.  Entries beyond those limits are reported as "at
least N" so nothing is dropped silently, and skipped entries are collapsed into
counted summaries so the warning channel stays bounded no matter how long the
input is.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any, List, Optional, Tuple

from .errors import ParseError
from .model import (
    MAX_MEMBERS_PER_METHOD,
    MAX_METHODS,
    MAX_NAME_LENGTH,
    MAX_SEQ,
    OP_LOAD,
    OP_STORE,
    OPS,
    Coclass,
    MemberAccess,
    Method,
    is_address,
    is_name,
    is_offset,
)

__all__ = ("UNREADABLE_LOCK", "NormalizedInput", "normalize_coclass")

_OP_ALIASES = MappingProxyType({
    "load": OP_LOAD,
    "read": OP_LOAD,
    "get": OP_LOAD,
    "r": OP_LOAD,
    "store": OP_STORE,
    "write": OP_STORE,
    "set": OP_STORE,
    "w": OP_STORE,
})
"""Accepted spellings of the two access operations (lower-cased before lookup)."""


class NormalizedInput:
    """The validated coclass and the warnings raised while reading the payload."""

    __slots__ = ("coclass", "warnings")

    def __init__(self, coclass: Coclass, warnings: Tuple[str, ...]) -> None:
        self.coclass = coclass
        self.warnings = warnings

    def __repr__(self) -> str:
        return f"<NormalizedInput {self.coclass.name!r} warnings={len(self.warnings)}>"


def _as_text(value: Any) -> str:
    """A field that should be a string, or ``""`` when it is not usable as one."""
    return value if isinstance(value, str) and "\x00" not in value else ""


UNREADABLE_LOCK = "<unreadable lock name>"
"""Lock name kept for a ``lock`` field that is present but cannot be read as text.

It names no recognised primitive, so :func:`~.locks.is_protected` treats the
access as unprotected (fail closed) instead of folding a failed read into the
trusted "unnamed lock" case.
"""


def _bool(value: Any) -> bool:
    """A strict boolean read: only ``True``/``False`` are truthy, never 1 or "yes"."""
    return value is True


def _offset(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if is_offset(value) else None


def _op(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    canonical = _OP_ALIASES.get(value.strip().lower())
    return canonical if canonical in OPS else None


def _seq_valid(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and 0 <= value <= MAX_SEQ


def _seq(value: Any, fallback: int) -> int:
    return value if _seq_valid(value) else fallback


def _has_invalid_seq(entry: Any) -> bool:
    """True when ``entry`` carries a ``seq`` that is present (not None) but unusable."""
    if not isinstance(entry, Mapping):
        return False
    value = entry.get("seq")
    return value is not None and not _seq_valid(value)


def _lock_name(entry: Mapping) -> Tuple[str, bool]:
    """The access's lock name, and whether a present ``lock`` field was unreadable.

    An absent, None or empty ``lock`` means "unnamed"; a value that is not text
    (or contains NUL) becomes :data:`UNREADABLE_LOCK`, which never counts as a
    recognised lock.
    """
    value = entry.get("lock")
    if value is None:
        return "", False
    text = _as_text(value)
    if text or value == "":
        return text, False
    return UNREADABLE_LOCK, True


def _address(entry: Mapping) -> Tuple[Optional[int], bool]:
    """The access's optional instruction address, and whether a present ``address`` was unusable.

    An absent or None ``address`` means "unknown"; any other value that is not
    an integer from 0 to 2**64-1 is dropped (the access itself is kept).
    """
    value = entry.get("address")
    if value is None:
        return None, False
    if is_address(value):
        return value, False
    return None, True


def _member(entry: Any, position: int, positional: bool) -> Tuple[Optional[MemberAccess], bool, bool]:
    """One :class:`MemberAccess` from a payload member (None when unusable), whether its lock was
    unreadable, and whether a present ``address`` was unusable.

    ``positional`` makes the access order the entry's list position, ignoring
    any explicit ``seq`` (used when a method carries an invalid ``seq``, so the
    two scales are never mixed).
    """
    if not isinstance(entry, Mapping):
        return None, False, False
    offset = _offset(entry.get("offset"))
    op = _op(entry.get("op"))
    if offset is None or op is None:
        return None, False, False
    lock, unreadable = _lock_name(entry)
    address, bad_address = _address(entry)
    try:
        access = MemberAccess(
            offset=offset,
            op=op,
            dominated_by_lock=_bool(entry.get("dominated_by_lock")),
            lock=lock[:1024],
            atomic=_bool(entry.get("atomic")),
            seq=position if positional else _seq(entry.get("seq"), position),
            address=address,
        )
    except (ValueError, TypeError):
        return None, False, False
    return access, unreadable, bad_address


def _plural(count: int, singular: str, plural: str) -> str:
    """``"1 <singular>"`` or ``"<count> <plural>"`` so summaries read naturally."""
    return f"1 {singular}" if count == 1 else f"{count} {plural}"


class _MethodOutcome:
    """What normalising one payload method entry produced, for bounded summaries.

    ``method`` is None when the entry was skipped (``reason`` says why);
    ``members_not_list`` marks a built method whose ``members`` field was not a
    list (treated as empty); ``member_overflow`` is how many member entries lay
    beyond :data:`~.model.MAX_MEMBERS_PER_METHOD` (0 when none);
    ``skipped_members`` counts examined member entries that were unusable;
    ``unreadable_locks`` counts accesses whose ``lock`` field could not be read;
    ``invalid_seq`` marks a method whose explicit ``seq`` values were dropped
    for list order; ``renamed`` marks a method given a fallback name.  The
    caller folds these into counted "at least N" notes, so neither a huge nor an
    all-invalid entry list can grow the warning channel without bound.
    """

    __slots__ = ("method", "reason", "members_not_list", "member_overflow", "skipped_members",
                 "unreadable_locks", "invalid_seq", "renamed", "index", "bad_addresses")

    def __init__(self, method: Optional[Method], reason: str,
                 members_not_list: bool, member_overflow: int, skipped_members: int = 0,
                 unreadable_locks: int = 0, invalid_seq: bool = False, renamed: bool = False,
                 index: int = 0, bad_addresses: int = 0) -> None:
        self.method = method
        self.reason = reason
        self.members_not_list = members_not_list
        self.member_overflow = member_overflow
        self.skipped_members = skipped_members
        self.unreadable_locks = unreadable_locks
        self.invalid_seq = invalid_seq
        self.renamed = renamed
        self.index = index
        self.bad_addresses = bad_addresses


def _method(entry: Any, index: int) -> _MethodOutcome:
    """Normalise one payload method entry into a :class:`_MethodOutcome`.

    Reads at most :data:`~.model.MAX_MEMBERS_PER_METHOD` member entries whatever
    their contents, so an oversized or all-invalid member list cannot drive
    unbounded work.
    """
    if not isinstance(entry, Mapping):
        return _MethodOutcome(None, "not a mapping", False, 0)
    name = _as_text(entry.get("name")).strip()
    renamed = not is_name(name)
    if renamed:
        name = f"method_{index}"
    raw_members = entry.get("members")
    if raw_members is None:
        raw_members = ()
    members_not_list = isinstance(raw_members, (str, bytes)) or not isinstance(raw_members, Sequence)
    if members_not_list:
        raw_members = ()
    accesses: List[MemberAccess] = []
    overflow = 0
    skipped = 0
    unreadable_locks = 0
    bad_addresses = 0
    examined = min(len(raw_members), MAX_MEMBERS_PER_METHOD)
    if len(raw_members) > examined:
        overflow = len(raw_members) - examined
    # One invalid seq would put explicit and positional orders on mixed scales,
    # so the whole method falls back to list order (noted in a warning).
    invalid_seq = any(_has_invalid_seq(raw_members[position]) for position in range(examined))
    for position in range(examined):
        access, unreadable, bad_address = _member(raw_members[position], position, invalid_seq)
        if access is None:
            skipped += 1
            continue
        accesses.append(access)
        if unreadable:
            unreadable_locks += 1
        if bad_address:
            bad_addresses += 1
    try:
        method = Method(name=name, accesses=tuple(accesses))
    except (ValueError, TypeError):
        return _MethodOutcome(None, "could not be built", False, 0)
    return _MethodOutcome(method, "", members_not_list, overflow, skipped, unreadable_locks,
                          invalid_seq, renamed, index, bad_addresses)


def _unique_fallback(index: int, taken: set) -> str:
    """A fallback method name for entry ``index`` that no other kept method uses."""
    candidate = f"method_{index}"
    suffix = 1
    while candidate in taken:
        candidate = f"method_{index}_{suffix}"
        suffix += 1
    return candidate


def normalize_coclass(payload: Any) -> NormalizedInput:
    """Validate ``payload`` into a :class:`~.model.Coclass`.

    Raises :class:`ParseError` only when the payload is fundamentally the wrong
    shape; individual bad methods or members are skipped with a warning.
    """
    if not isinstance(payload, Mapping):
        raise ParseError(f"the analysis payload must be a mapping, got {type(payload).__name__}")
    threading = payload.get("threading_model", "")
    if not isinstance(threading, str):
        raise ParseError(f"threading_model must be a string, got {type(threading).__name__}")
    raw_methods = payload.get("methods")
    if raw_methods is None:
        raw_methods = ()
    if isinstance(raw_methods, (str, bytes)) or not isinstance(raw_methods, Sequence):
        raise ParseError("methods must be a list of method objects")
    raw_name = payload.get("coclass")
    name = _as_text(raw_name).strip()
    coclass_renamed = False
    if not is_name(name):
        coclass_renamed = raw_name is not None
        name = "coclass"
    outcomes: List[_MethodOutcome] = []
    skipped_not_mapping = 0
    skipped_unbuilt = 0
    bad_members_list = 0
    capped_members = 0
    capped_at_least = 0
    skipped_members = 0
    unreadable_locks = 0
    bad_addresses = 0
    invalid_seq_methods = 0
    dropped = 0
    for index, raw in enumerate(raw_methods):
        if index >= MAX_METHODS:
            dropped = len(raw_methods) - index
            break
        outcome = _method(raw, index)
        if outcome.method is None:
            if outcome.reason == "not a mapping":
                skipped_not_mapping += 1
            else:
                skipped_unbuilt += 1
            continue
        outcomes.append(outcome)
        skipped_members += outcome.skipped_members
        unreadable_locks += outcome.unreadable_locks
        bad_addresses += outcome.bad_addresses
        if outcome.invalid_seq:
            invalid_seq_methods += 1
        if outcome.members_not_list:
            bad_members_list += 1
        if outcome.member_overflow:
            capped_members += 1
            capped_at_least = max(capped_at_least, MAX_MEMBERS_PER_METHOD + outcome.member_overflow)
    # A fallback name must not collide with a real method name (or another fallback).
    taken = {outcome.method.name for outcome in outcomes if not outcome.renamed}
    methods: List[Method] = []
    renamed_methods = 0
    for outcome in outcomes:
        method = outcome.method
        if outcome.renamed:
            renamed_methods += 1
            fallback = _unique_fallback(outcome.index, taken)
            if fallback != method.name:
                method = Method(name=fallback, accesses=method.accesses)
            taken.add(method.name)
        methods.append(method)
    warnings: List[str] = []
    if skipped_not_mapping:
        warnings.append(f"{_plural(skipped_not_mapping, 'method entry', 'method entries')} skipped: not a mapping")
    if skipped_unbuilt:
        warnings.append(f"{_plural(skipped_unbuilt, 'method entry', 'method entries')} skipped: could not be built")
    if skipped_members:
        warnings.append(
            f"{_plural(skipped_members, 'member entry', 'member entries')} skipped: "
            f"not a mapping, or unusable offset or op"
        )
    if unreadable_locks:
        warnings.append(
            f"{_plural(unreadable_locks, 'member access', 'member accesses')}: lock name could not be read, "
            f"treated as unprotected"
        )
    if bad_addresses:
        warnings.append(
            f"{_plural(bad_addresses, 'member access', 'member accesses')}: address unusable, "
            f"shown without an address"
        )
    if invalid_seq_methods:
        warnings.append(
            f"{_plural(invalid_seq_methods, 'method', 'methods')}: invalid seq value, "
            f"access order taken from list position instead"
        )
    if renamed_methods:
        warnings.append(
            f"{_plural(renamed_methods, 'method', 'methods')}: name missing or unusable, "
            f"shown as method_<index>"
        )
    if coclass_renamed:
        warnings.append("coclass name unusable, shown as 'coclass'")
    if len(threading) > MAX_NAME_LENGTH:
        warnings.append(
            f"threading_model truncated to its first {MAX_NAME_LENGTH} of {len(threading)} characters"
        )
    if bad_members_list:
        warnings.append(f"{_plural(bad_members_list, 'method', 'methods')}: members is not a list, treated as empty")
    if capped_members:
        warnings.append(
            f"{_plural(capped_members, 'method', 'methods')}: member accesses capped at "
            f"{MAX_MEMBERS_PER_METHOD} (at least {capped_at_least} member entries present in the largest)"
        )
    if dropped:
        warnings.append(
            f"examined the first {MAX_METHODS} method entries; "
            f"kept {len(methods)} of at least {MAX_METHODS + dropped}"
        )
    try:
        coclass = Coclass(
            name=name,
            threading_model=threading[:MAX_NAME_LENGTH],
            methods=tuple(methods),
            dropped_methods=dropped,
        )
    except (ValueError, TypeError) as exc:
        raise ParseError(f"the payload could not be assembled: {exc}") from None
    return NormalizedInput(coclass, tuple(warnings))
