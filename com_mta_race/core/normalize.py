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
             "lock": "", "atomic": False, "seq": 1},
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
    MAX_SEQ,
    OP_LOAD,
    OP_STORE,
    OPS,
    Coclass,
    MemberAccess,
    Method,
    is_name,
    is_offset,
)

__all__ = ("NormalizedInput", "normalize_coclass")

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


def _seq(value: Any, fallback: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_SEQ:
        return fallback
    return value


def _member(entry: Any, position: int) -> Optional[MemberAccess]:
    """One :class:`MemberAccess` from a payload member, or None when it is unusable."""
    if not isinstance(entry, Mapping):
        return None
    offset = _offset(entry.get("offset"))
    op = _op(entry.get("op"))
    if offset is None or op is None:
        return None
    lock = _as_text(entry.get("lock"))
    try:
        return MemberAccess(
            offset=offset,
            op=op,
            dominated_by_lock=_bool(entry.get("dominated_by_lock")),
            lock=lock[:1024],
            atomic=_bool(entry.get("atomic")),
            seq=_seq(entry.get("seq"), position),
        )
    except (ValueError, TypeError):
        return None


def _plural(count: int, singular: str, plural: str) -> str:
    """``"1 <singular>"`` or ``"<count> <plural>"`` so summaries read naturally."""
    return f"1 {singular}" if count == 1 else f"{count} {plural}"


class _MethodOutcome:
    """What normalising one payload method entry produced, for bounded summaries.

    ``method`` is None when the entry was skipped (``reason`` says why);
    ``members_not_list`` marks a built method whose ``members`` field was not a
    list (treated as empty); ``member_overflow`` is how many member entries lay
    beyond :data:`~.model.MAX_MEMBERS_PER_METHOD` (0 when none).  The caller
    folds these into counted "at least N" notes, so neither a huge nor an
    all-invalid entry list can grow the warning channel without bound.
    """

    __slots__ = ("method", "reason", "members_not_list", "member_overflow")

    def __init__(self, method: Optional[Method], reason: str,
                 members_not_list: bool, member_overflow: int) -> None:
        self.method = method
        self.reason = reason
        self.members_not_list = members_not_list
        self.member_overflow = member_overflow


def _method(entry: Any, index: int) -> _MethodOutcome:
    """Normalise one payload method entry into a :class:`_MethodOutcome`.

    Reads at most :data:`~.model.MAX_MEMBERS_PER_METHOD` member entries whatever
    their contents, so an oversized or all-invalid member list cannot drive
    unbounded work.
    """
    if not isinstance(entry, Mapping):
        return _MethodOutcome(None, "not a mapping", False, 0)
    name = _as_text(entry.get("name")).strip()
    if not is_name(name):
        name = f"method_{index}"
    raw_members = entry.get("members")
    if raw_members is None:
        raw_members = ()
    members_not_list = isinstance(raw_members, (str, bytes)) or not isinstance(raw_members, Sequence)
    if members_not_list:
        raw_members = ()
    accesses: List[MemberAccess] = []
    overflow = 0
    for position, raw in enumerate(raw_members):
        if position >= MAX_MEMBERS_PER_METHOD:
            overflow = len(raw_members) - position
            break
        access = _member(raw, position)
        if access is not None:
            accesses.append(access)
    try:
        method = Method(name=name, accesses=tuple(accesses))
    except (ValueError, TypeError):
        return _MethodOutcome(None, "could not be built", False, 0)
    return _MethodOutcome(method, "", members_not_list, overflow)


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
    name = _as_text(payload.get("coclass")).strip()
    if not is_name(name):
        name = "coclass"
    methods: List[Method] = []
    skipped_not_mapping = 0
    skipped_unbuilt = 0
    bad_members_list = 0
    capped_members = 0
    capped_at_least = 0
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
        methods.append(outcome.method)
        if outcome.members_not_list:
            bad_members_list += 1
        if outcome.member_overflow:
            capped_members += 1
            capped_at_least = max(capped_at_least, MAX_MEMBERS_PER_METHOD + outcome.member_overflow)
    warnings: List[str] = []
    if skipped_not_mapping:
        warnings.append(f"{_plural(skipped_not_mapping, 'method entry', 'method entries')} skipped: not a mapping")
    if skipped_unbuilt:
        warnings.append(f"{_plural(skipped_unbuilt, 'method entry', 'method entries')} skipped: could not be built")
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
            threading_model=threading[:1024],
            methods=tuple(methods),
            dropped_methods=dropped,
        )
    except (ValueError, TypeError) as exc:
        raise ParseError(f"the payload could not be assembled: {exc}") from None
    return NormalizedInput(coclass, tuple(warnings))
