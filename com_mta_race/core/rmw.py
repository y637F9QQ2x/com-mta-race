"""Per-method read-modify-write analysis over the member accesses.

A read-modify-write (RMW) on ``this + offset`` is a load of that member
followed, later in the method, by a store to the same member: the method reads
the shared field, computes from it, and writes it back.  When two MTA threads
run such a method concurrently and nothing serialises the read and the write,
their updates can interleave and one can be lost, which is the core of the
COMRace shape.

This module summarises, per method and per offset, what the method does to each
member: whether it reads it, writes it, performs an unprotected write (see
:mod:`.locks`) and whether it forms an unprotected read-modify-write.  The
cross-method pairing is in :mod:`.pairs`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from .locks import is_protected
from .model import Method

__all__ = ("OffsetUse", "RmwFinding", "method_offset_use", "find_rmw")


@dataclass(frozen=True)
class OffsetUse:
    """How one method touches one ``this + offset`` member."""

    offset: int
    has_load: bool
    has_store: bool
    has_unprotected_store: bool
    has_unprotected_rmw: bool
    store_address: Optional[int] = None
    """Address of the method's first unprotected store to the member that has a known address.

    None when no unprotected store has a known address.  An earlier unprotected
    store without an address is skipped, so this may point at a later store.
    """

    @property
    def writes(self) -> bool:
        return self.has_store


@dataclass(frozen=True)
class RmwFinding:
    """An unprotected read-modify-write of ``offset`` inside ``method``."""

    method: str
    offset: int
    load_seq: int
    store_seq: int


def _sorted_accesses(method: Method) -> Tuple:
    """The method's accesses in execution order (by ``seq``, then original order)."""
    return tuple(sorted(enumerate(method.accesses), key=lambda pair: (pair[1].seq, pair[0])))


def method_offset_use(method: Method) -> Dict[int, OffsetUse]:
    """A map from every offset the method touches to how it touches it."""
    loads: Dict[int, bool] = {}
    stores: Dict[int, bool] = {}
    unprotected_store: Dict[int, bool] = {}
    store_address: Dict[int, int] = {}
    for _, access in _sorted_accesses(method):
        if access.is_load:
            loads[access.offset] = True
        else:
            stores[access.offset] = True
            if not is_protected(access):
                unprotected_store[access.offset] = True
                if access.address is not None and access.offset not in store_address:
                    store_address[access.offset] = access.address
    rmw = {finding.offset for finding in find_rmw(method)}
    result: Dict[int, OffsetUse] = {}
    for offset in sorted(set(loads) | set(stores)):
        result[offset] = OffsetUse(
            offset=offset,
            has_load=loads.get(offset, False),
            has_store=stores.get(offset, False),
            has_unprotected_store=unprotected_store.get(offset, False),
            has_unprotected_rmw=offset in rmw,
            store_address=store_address.get(offset),
        )
    return result


def find_rmw(method: Method) -> Tuple[RmwFinding, ...]:
    """Unprotected read-modify-writes in ``method``: a load, then a later unprotected store, same offset.

    The earliest load of each offset is paired with the first unprotected store
    of that offset that comes after it.  A store under a dominating lock or an
    interlocked atomic is not an unprotected RMW.
    """
    first_load: Dict[int, int] = {}
    findings = []
    seen_offsets = set()
    for _, access in _sorted_accesses(method):
        offset = access.offset
        if access.is_load:
            if offset not in first_load:
                first_load[offset] = access.seq
            continue
        # a store
        if offset in first_load and offset not in seen_offsets and not is_protected(access):
            findings.append(RmwFinding(method.name, offset, first_load[offset], access.seq))
            seen_offsets.add(offset)
    return tuple(findings)
