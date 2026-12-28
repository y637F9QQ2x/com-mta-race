"""Rank the method pairs that can race on a shared ``this + offset`` member.

This is the COMRace artifact: given a coclass that can run concurrently in the
MTA (see :mod:`.apartment`), find the pairs of methods that touch the same
member offset where at least one side performs an unprotected write (see
:mod:`.locks`), so two MTA threads calling them can lose an update or read torn
state.

A pair can be two different methods or one method paired with itself (the same
method invoked on two threads at once).  Constructors and destructors (by the
C++ naming rule, see :func:`is_lifetime_method`) are not paired: a COM object
is not reachable from another thread while it is being built, nor once its
last reference is gone and it is being torn down, so their member writes
(the vtable pointer at ``this+0x0`` among them) cannot race a method on
another MTA thread.  Severity ranks write-write conflicts
and read-modify-write lost updates above a read racing a write.  Work is
bounded: the number of methods considered per offset and the total pairs
emitted are capped, and any cap reports "at least N" rather than dropping data
silently.  High-severity pairs are collected before medium ones, so the pair
cap drops the least severe pairs first.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Dict, List, Optional, Tuple

from .apartment import Apartment
from .model import Coclass
from .rmw import OffsetUse, method_offset_use

__all__ = (
    "MAX_ACCESSORS_PER_OFFSET",
    "MAX_PAIRS",
    "RacePair",
    "SEVERITY_HIGH",
    "SEVERITY_LOW",
    "SEVERITY_MEDIUM",
    "RankedPairs",
    "is_lifetime_method",
    "rank_pairs",
)

#: MSVC mangled-name prefixes of a constructor (``??0``), destructor (``??1``),
#: vbase destructor (``??_D``), vector deleting destructor (``??_E``) and scalar
#: deleting destructor (``??_G``).
_MANGLED_LIFETIME_PREFIXES = ("??0", "??1", "??_D", "??_E", "??_G")


def _split_last_scope(name: str) -> Tuple[str, str]:
    """``(qualifier, last component)`` of a demangled name, split at the last ``::``.

    Only ``::`` outside template arguments, outside MSVC quoted scopes
    (```anonymous namespace'``) and before any parameter list counts.  A name
    without such a ``::`` gives ``("", name)``.
    """
    angle = 0
    quote = 0
    split = -1
    end = len(name)
    index = 0
    while index < len(name):
        char = name[index]
        if char == "<":
            angle += 1
        elif char == ">":
            angle = max(0, angle - 1)
        elif char == "`":
            quote += 1
        elif char == "'" and quote:
            quote -= 1
        elif char == "(" and angle == 0 and quote == 0:
            end = index
            break
        elif char == ":" and angle == 0 and quote == 0 and name.startswith("::", index):
            split = index
            index += 2
            continue
        index += 1
    if split <= 0:
        return "", name[:end].strip()
    return name[:split], name[split + 2:end].strip()


def _bare(component: str) -> str:
    """``component`` without template arguments or a leading return type / calling convention."""
    angle = 0
    kept = []
    for char in component:
        if char == "<":
            angle += 1
        elif char == ">":
            angle = max(0, angle - 1)
        elif angle == 0:
            kept.append(char)
    words = "".join(kept).split()
    return words[-1] if words else ""


def is_lifetime_method(name: str) -> bool:
    """True when ``name`` is a C++ constructor or destructor.

    Decided by the language's naming rule, not by a list of classes: an MSVC
    mangled ctor/dtor prefix (``??0``, ``??1``, ``??_D``, ``??_E``, ``??_G``),
    a demangled last component that starts with ``~`` or is a compiler
    ``deleting destructor'``, or a last component equal to its class's own
    name (``CFoo::CFoo``, ``ns::CFoo<int>::CFoo``).  An unqualified name
    (``sub_1800010a0``, ``Release``) is never one.
    """
    if not isinstance(name, str) or not name:
        return False
    text = name.strip()
    if text.startswith(_MANGLED_LIFETIME_PREFIXES):
        return True
    qualifier, last = _split_last_scope(text)
    if not qualifier or not last:
        return False
    if last.startswith("~") or last.endswith("deleting destructor'"):
        return True
    _, owner = _split_last_scope(qualifier)
    method = _bare(last)
    return bool(method) and method == _bare(owner)

SEVERITY_HIGH = "high"
SEVERITY_MEDIUM = "medium"
SEVERITY_LOW = "low"
_SEVERITY_RANK = MappingProxyType({SEVERITY_HIGH: 0, SEVERITY_MEDIUM: 1, SEVERITY_LOW: 2})

MAX_ACCESSORS_PER_OFFSET = 1024
"""Most methods considered for one offset before the rest are noted and skipped."""
MAX_PAIRS = 20000
"""Most ranked pairs emitted before the rest are noted and skipped."""


@dataclass(frozen=True)
class RacePair:
    """A ranked thread-unsafe method pair on one shared member offset."""

    method_a: str
    method_b: str
    offset: int
    reflexive: bool
    severity: str
    access_kind: str
    rmw: bool
    rationale: str
    address: Optional[int] = None
    """Address of the first unprotected store with a known address that makes this pair race (None when none is known)."""

    @property
    def sort_key(self) -> Tuple:
        return (_SEVERITY_RANK.get(self.severity, 9), self.offset, self.method_a, self.method_b)


@dataclass(frozen=True)
class RankedPairs:
    """The ranked pairs and any note about capped work."""

    pairs: Tuple[RacePair, ...]
    warnings: Tuple[str, ...]


def _store_address(use_a: OffsetUse, use_b: OffsetUse) -> Optional[int]:
    """The first known unprotected store address of the pair, method A's first."""
    for use in (use_a, use_b):
        if use.has_unprotected_store and use.store_address is not None:
            return use.store_address
    return None


def _pair(name_a: str, use_a: OffsetUse, name_b: str, use_b: OffsetUse, offset: int) -> RacePair:
    both_store = use_a.has_store and use_b.has_store
    both_unprotected = use_a.has_unprotected_store and use_b.has_unprotected_store
    rmw = use_a.has_unprotected_rmw or use_b.has_unprotected_rmw
    if both_store:
        kind = "write-write"
        severity = SEVERITY_HIGH
    else:
        kind = "read-write"
        severity = SEVERITY_HIGH if rmw else SEVERITY_MEDIUM
    # Exactly one endpoint of a pair is guaranteed to be an unprotected writer;
    # the partner may be a lock-dominated write, so only call both unsynchronised
    # when both stores are in fact unprotected.
    if rmw:
        detail = "unsynchronised read-modify-write can lose an update"
    elif both_store:
        detail = (
            "two unsynchronised writers can corrupt the member" if both_unprotected
            else "an unsynchronised writer races a concurrent write and can corrupt the member"
        )
    else:
        detail = "an unsynchronised writer can tear a concurrent read"
    rationale = f"{name_a} and {name_b} race on this+{offset:#x}: {detail}"
    return RacePair(name_a, name_b, offset, False, severity, kind, rmw, rationale, _store_address(use_a, use_b))


def _reflexive(name: str, use: OffsetUse, offset: int) -> RacePair:
    rmw = use.has_unprotected_rmw
    detail = "unsynchronised read-modify-write can lose an update" if rmw else (
        "two concurrent writers can corrupt the member"
    )
    rationale = f"{name} racing against itself on this+{offset:#x}: {detail}"
    return RacePair(name, name, offset, True, SEVERITY_HIGH, "write-write", rmw, rationale, use.store_address)


class _Collector:
    """The pairs emitted so far, refusing more once :data:`MAX_PAIRS` are held."""

    __slots__ = ("pairs", "capped")

    def __init__(self) -> None:
        self.pairs: List[RacePair] = []
        self.capped = False

    def add(self, pair_factory) -> bool:
        """Append one pair unless the cap is full; a pair refused at the cap marks the result capped."""
        if len(self.pairs) >= MAX_PAIRS:
            self.capped = True
            return False
        self.pairs.append(pair_factory())
        return True


def rank_pairs(coclass: Coclass, apartment: Apartment) -> RankedPairs:
    """Rank the racing method pairs of ``coclass`` under ``apartment``.

    Returns no pairs when the apartment model serialises the object (no MTA
    race is possible); otherwise the conflicting pairs, most severe first.
    """
    if not apartment.concurrent:
        return RankedPairs((), ())
    uses = [(method.name, method_offset_use(method)) for method in coclass.methods]
    by_offset: Dict[int, List[Tuple[int, OffsetUse]]] = {}
    for index, (name, use_map) in enumerate(uses):
        if is_lifetime_method(name):
            continue  # not reachable from another thread while it runs (see the module docstring)
        for offset, use in use_map.items():
            by_offset.setdefault(offset, []).append((index, use))
    warnings: List[str] = []
    groups = []
    capped_offsets = 0
    busiest_offset = 0
    busiest_count = 0
    for offset in sorted(by_offset):
        accessors = by_offset[offset]
        if len(accessors) > MAX_ACCESSORS_PER_OFFSET:
            capped_offsets += 1
            if len(accessors) > busiest_count:
                busiest_offset, busiest_count = offset, len(accessors)
            accessors = accessors[:MAX_ACCESSORS_PER_OFFSET]
        writers = [(index, use) for index, use in accessors if use.has_unprotected_store]
        if writers:
            storers = [(index, use) for index, use in accessors if use.has_store]
            readers = [(index, use) for index, use in accessors if not use.has_store]
            groups.append((offset, accessors, writers, storers, readers))
    if capped_offsets:
        # One counted summary, however many offsets hit the cap, so the warning
        # channel stays bounded.
        if capped_offsets == 1:
            warnings.append(
                f"offset {busiest_offset:#x}: considered {MAX_ACCESSORS_PER_OFFSET} of at least "
                f"{busiest_count} methods"
            )
        else:
            warnings.append(
                f"{capped_offsets} offsets: considered {MAX_ACCESSORS_PER_OFFSET} methods each; the busiest, "
                f"offset {busiest_offset:#x}, has at least {busiest_count} methods"
            )
    collected = _Collector()
    emit = collected.add

    # Pass 1 emits every high-severity pair (reflexive writers, writer against a
    # store, and an RMW writer against anything); pass 2 emits the medium
    # read-write pairs (a plain writer against a pure reader).  Every pair
    # enumerated is emitted, so the cap bounds the work, and a cap drops the
    # least severe pairs first.
    for offset, accessors, writers, storers, _ in groups:
        if collected.capped:
            break
        seen = set()
        for wi, w_use in writers:
            if collected.capped:
                break
            # The same method on two MTA threads is itself a race when it writes unsynchronised.
            if (wi, wi) not in seen:
                seen.add((wi, wi))
                if not emit(lambda wi=wi, w_use=w_use: _reflexive(uses[wi][0], w_use, offset)):
                    break
            partners = accessors if w_use.has_unprotected_rmw else storers
            for ai, _ in partners:
                if ai == wi:
                    continue
                key = (min(wi, ai), max(wi, ai))
                if key in seen:
                    continue
                seen.add(key)
                first, second = key
                if not emit(lambda first=first, second=second: _pair(
                        uses[first][0], uses[first][1][offset], uses[second][0], uses[second][1][offset], offset)):
                    break
    for offset, _, writers, _, readers in groups:
        if collected.capped:
            break
        for wi, w_use in writers:
            if collected.capped:
                break
            if w_use.has_unprotected_rmw:
                continue  # already paired with every reader in pass 1
            for ai, _ in readers:
                first, second = min(wi, ai), max(wi, ai)
                if not emit(lambda first=first, second=second: _pair(
                        uses[first][0], uses[first][1][offset], uses[second][0], uses[second][1][offset], offset)):
                    break
    pairs = collected.pairs
    if collected.capped:
        warnings.append(
            f"emitted the {MAX_PAIRS} most severe pairs; at least {MAX_PAIRS + 1} racing pairs exist"
        )
    pairs.sort(key=lambda pair: pair.sort_key)
    return RankedPairs(tuple(pairs), tuple(warnings))
