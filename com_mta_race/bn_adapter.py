"""Bridge between Binary Ninja objects and the pure-Python core.

Everything that touches the Binary Ninja API lives here.  The adapter turns a
live :class:`BinaryView` into the ``bn_analysis`` payloads the core consumes:

* it groups functions into candidate coclasses by the type of their first
  (``this``) pointer parameter (:func:`coclass_of`);
* for each method it walks High Level IL and records every load and store of a
  ``this + offset`` member, whether a lock dominates it and whether it is an
  interlocked atomic (:func:`method_members`);
* it assembles one payload per coclass and runs the core on it
  (:func:`analyze_view`).

Lock dominance here is a bounded heuristic: a running depth over the High Level
IL in operand order, raised by ``EnterCriticalSection`` / ``AcquireSRWLock*``
and lowered by ``LeaveCriticalSection`` / ``ReleaseSRWLock*``.  Precise
dominance (from a dominator tree) is supplied through the payload on the
orchestrator path; the limitation is documented in the README.  Every read of a
Binary Ninja object is guarded, so a malformed object is skipped rather than
breaking the command.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, List, Optional, Tuple

import binaryninja as bn

from .core.locks import ATOMIC, CRITICAL_SECTION, SRW_LOCK, classify_lock
from .core.model import MAX_MEMBERS_PER_METHOD, MAX_METHODS, MAX_OFFSET, OP_LOAD, OP_STORE
from .core.report import Report, analyze

__all__ = [
    "LOGGER_NAME",
    "MAX_FUNCTIONS",
    "MAX_NODES_PER_METHOD",
    "analyze_view",
    "coclass_of",
    "coclass_payloads",
    "log_error",
    "log_info",
    "log_warn",
    "method_members",
]

LOGGER_NAME = "COM MTA Race Finder"
MAX_FUNCTIONS = 200_000
"""Most functions scanned in one view."""
MAX_NODES_PER_METHOD = 200_000
"""Most High Level IL nodes walked for one method before the walk stops."""

_FIELD_OPS = frozenset({"DEREF_FIELD", "STRUCT_FIELD", "DEREF_FIELD_SSA"})
_DEREF_OPS = frozenset({"DEREF", "DEREF_SSA"})
_INDEX_OPS = frozenset({"ARRAY_INDEX", "ARRAY_INDEX_SSA"})
_OFFSET_CONST_OPS = frozenset({"CONST", "CONST_PTR"})
_VAR_OPS = frozenset({"VAR", "VAR_SSA", "VAR_SSA_PARTIAL"})
_CALL_OPS = frozenset({"CALL", "TAILCALL", "CALL_SSA", "SYSCALL", "SYSCALL_SSA"})
_ASSIGN_OPS = frozenset({"ASSIGN", "VAR_INIT", "VAR_INIT_SSA", "ASSIGN_MEM_SSA", "ASSIGN_UNPACK", "ASSIGN_UNPACK_MEM_SSA"})
_CONST_OPS = frozenset({"CONST", "CONST_PTR", "IMPORT", "EXTERN_PTR"})

StopCheck = Optional[Callable[[], Any]]
Progress = Optional[Callable[[int, int], Any]]


def log_info(text: str) -> None:
    bn.log_info(text, LOGGER_NAME)


def log_warn(text: str) -> None:
    bn.log_warn(text, LOGGER_NAME)


def log_error(text: str) -> None:
    bn.log_error(text, LOGGER_NAME)


def _safe(func: Callable[[], Any], default: Any = None) -> Any:
    try:
        return func()
    except Exception:
        return default


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_expr(value: Any) -> bool:
    cls = type(value)
    return hasattr(cls, "operation") and hasattr(cls, "detailed_operands")


def _op(expr: Any) -> str:
    name = _safe(lambda: expr.operation.name)
    if isinstance(name, str) and name.startswith("HLIL_"):
        return name[5:]
    return ""


def _identity(var: Any) -> Optional[Tuple[int, int, int]]:
    """``(source type, index, storage)`` of a Variable or SSAVariable, or None."""
    if var is None:
        return None
    inner = _safe(lambda: var.var)  # an SSAVariable wraps a Variable
    target = inner if inner is not None else var
    try:
        identity = (int(target.source_type), int(target.index), int(target.storage))
    except Exception:
        return None
    return identity


def _base_is(expr: Any, identity: Tuple[int, int, int]) -> bool:
    """True when ``expr`` is a direct read of the variable with ``identity``."""
    if not _is_expr(expr) or _op(expr) not in _VAR_OPS:
        return False
    return _identity(_safe(lambda: expr.var)) == identity


def _child_exprs(expr: Any) -> List[Tuple[str, Any]]:
    """``(role, child)`` for every sub-expression of ``expr`` in operand order."""
    children: List[Tuple[str, Any]] = []
    operands = _safe(lambda: list(expr.detailed_operands), []) or []
    for entry in operands:
        if not isinstance(entry, (tuple, list)) or len(entry) < 2 or not isinstance(entry[0], str):
            continue
        role, value = entry[0], entry[1]
        if _is_expr(value):
            children.append((role, value))
        elif isinstance(value, (list, tuple)):
            for item in value:
                if _is_expr(item):
                    children.append((role, item))
    return children


def _ordered_children(expr: Any, op: str) -> List[Tuple[str, Any]]:
    """Children in evaluation order: for an assignment, the source before the destination."""
    children = _child_exprs(expr)
    if op in _ASSIGN_OPS:
        children.sort(key=lambda pair: pair[0] == "dest")
    return children


def _call_name(bv: Any, dest: Any) -> str:
    """The name of a call's target, resolved through a symbol or a function, or ``""``."""
    if not _is_expr(dest) or _op(dest) not in _CONST_OPS:
        return ""
    addr = _safe(lambda: dest.constant)
    if not _is_int(addr):
        return ""
    symbol = _safe(lambda: bv.get_symbol_at(addr))
    for read in (lambda: symbol.short_name, lambda: symbol.name):
        name = _safe(read)
        if isinstance(name, str) and name:
            return name
    func = _safe(lambda: bv.get_function_at(addr))
    for read in (lambda: func.symbol.short_name, lambda: func.name):
        name = _safe(read)
        if isinstance(name, str) and name:
            return name
    return ""


def _lock_direction(name: str) -> str:
    """``"acquire"``, ``"release"``, ``"atomic"`` or ``""`` for a call target name."""
    category = classify_lock(name)
    if category == ATOMIC:
        return "atomic"
    if category not in (CRITICAL_SECTION, SRW_LOCK):
        return ""
    lowered = name.lower()
    if "leave" in lowered or "release" in lowered:
        return "release"
    if "enter" in lowered or "acquire" in lowered:
        return "acquire"
    return ""


@dataclass
class _Walk:
    """Mutable state of one method's High Level IL walk."""

    bv: Any
    identity: Tuple[int, int, int]
    members: List[Dict[str, Any]] = field(default_factory=list)
    depth: int = 0
    seq: int = 0
    nodes: int = 0
    truncated: bool = False

    def record(self, offset: int, is_store: bool, atomic: bool) -> None:
        if len(self.members) >= MAX_MEMBERS_PER_METHOD:
            self.truncated = True
            return
        self.members.append({
            "offset": offset,
            "op": OP_STORE if is_store else OP_LOAD,
            "dominated_by_lock": self.depth > 0,
            "atomic": atomic,
            "seq": self.seq,
        })
        self.seq += 1


def _const_offset(expr: Any) -> Optional[int]:
    """The non-negative integer value of a constant expression, or None."""
    if not _is_expr(expr) or _op(expr) not in _OFFSET_CONST_OPS:
        return None
    value = _safe(lambda: expr.constant)
    return value if _is_int(value) and 0 <= value <= MAX_OFFSET else None


def _this_offset(expr: Any, op: str, identity: Tuple[int, int, int]) -> Optional[int]:
    """The ``this`` member offset that ``expr`` accesses, or None when it is not a member access.

    Typed ``this`` gives ``this->field`` (DEREF_FIELD / STRUCT_FIELD); an untyped
    ``this`` (``void*``, ``int64_t*``) gives ``*this``, ``*(this + CONST)`` and
    ``this[CONST]`` (scaled by the element size), which are recognised too.
    """
    if op in _FIELD_OPS:
        offset = _safe(lambda: expr.offset)
        if _is_int(offset) and _base_is(_safe(lambda: expr.src), identity):
            return offset
        return None
    if op in _DEREF_OPS:
        src = _safe(lambda: expr.src)
        if _base_is(src, identity):
            return 0
        if not _is_expr(src) or _op(src) != "ADD":
            return None
        left, right = _safe(lambda: src.left), _safe(lambda: src.right)
        if _base_is(left, identity):
            return _const_offset(right)
        if _base_is(right, identity):
            return _const_offset(left)
        return None
    if op in _INDEX_OPS:
        if not _base_is(_safe(lambda: expr.src), identity):
            return None
        index = _const_offset(_safe(lambda: expr.index))
        size = _safe(lambda: expr.size)
        if index is None or not _is_int(size) or size <= 0:
            return None
        offset = index * size
        return offset if offset <= MAX_OFFSET else None
    return None


def _roots(func: Any) -> List[Any]:
    """The top-level High Level IL statements of ``func``, SSA form preferred, or ``[]``."""
    hlil = _safe(lambda: func.hlil)
    if hlil is None:
        return []
    for form in (_safe(lambda: hlil.ssa_form), hlil):
        if form is None:
            continue
        statements = _safe(lambda form=form: list(form.instructions))
        if statements:
            return statements
        root = _safe(lambda form=form: form.root)
        if root is not None:
            return [root]
    return []


def method_members(bv: Any, func: Any, identity: Tuple[int, int, int]) -> Tuple[List[Dict[str, Any]], bool]:
    """The ``this`` member accesses of ``func``, and whether the walk was cut short.

    Each node is visited with its parent operation and whether it lies inside
    the parameters of an interlocked call.  Only member accesses inside that
    call's parameters are atomic; a later plain access to the same offset is
    not.  Taking a member's address (``&this->field``) reads no memory, so it is
    not recorded, except as the target of an interlocked call, which writes the
    member atomically.
    """
    walk = _Walk(bv, identity)
    for root in _roots(func):
        stack: List[Tuple[Any, str, str, bool]] = [(root, "", "", False)]
        while stack:
            if walk.nodes >= MAX_NODES_PER_METHOD:
                walk.truncated = True
                break
            expr, role, parent, atomic = stack.pop()
            if not _is_expr(expr):
                continue
            walk.nodes += 1
            op = _op(expr)
            interlocked = False
            if op in _CALL_OPS:
                direction = _lock_direction(_call_name(bv, _safe(lambda expr=expr: expr.dest)))
                if direction == "acquire":
                    walk.depth += 1
                elif direction == "release":
                    walk.depth = max(0, walk.depth - 1)
                elif direction == "atomic":
                    interlocked = True
            offset = _this_offset(expr, op, identity)
            if offset is not None:
                if parent == "ADDRESS_OF":
                    if atomic:
                        walk.record(offset, True, True)
                else:
                    walk.record(offset, role == "dest", atomic)
            for crole, child in reversed(_ordered_children(expr, op)):
                stack.append((child, crole, op, atomic or (interlocked and crole == "params")))
        if walk.truncated:
            break
    return walk.members, walk.truncated


def _coclass_name(type_text: str) -> str:
    """A coclass display name from a pointer type's text (``struct CFoo *`` -> ``CFoo``)."""
    text = type_text.strip().rstrip("*").strip()
    for prefix in ("struct ", "class ", "const "):
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
    return text or type_text.strip() or "coclass"


def coclass_of(func: Any) -> Optional[Tuple[str, Tuple[int, int, int]]]:
    """``(coclass name, this identity)`` when ``func`` is a method (first param a pointer), else None."""
    params = _safe(lambda: list(func.parameter_vars), []) or []
    if not params:
        return None
    this = params[0]
    identity = _identity(this)
    if identity is None:
        return None
    type_obj = _safe(lambda: this.type)
    if type_obj is None:
        return None
    is_pointer = _safe(lambda: type_obj.type_class.name == "PointerTypeClass", False)
    text = _safe(lambda: str(type_obj), "") or ""
    if not is_pointer and not text.strip().endswith("*"):
        return None
    return _coclass_name(text), identity


@dataclass
class _Scan:
    """Grouped coclass payloads and the truncation notes raised while collecting them."""

    payloads: List[Dict[str, Any]] = field(default_factory=list)
    notes: Dict[str, List[str]] = field(default_factory=dict)


def _scan(bv: Any, threading_model: str, should_stop: StopCheck, progress: Progress = None,
          only_coclass: Optional[str] = None) -> _Scan:
    """Group candidate methods into one payload per coclass, recording every cap it hits.

    Truncation is never silent: a method dropped at :data:`MAX_METHODS`, and a
    method whose member walk stopped at :data:`MAX_MEMBERS_PER_METHOD` or
    :data:`MAX_NODES_PER_METHOD`, each add an "at least N" note so the report
    and the log say that data was left out.  ``progress(done, total)`` is called
    every 256 functions; with ``only_coclass`` set, only the methods of that
    coclass are walked.
    """
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    notes: Dict[str, List[str]] = {}
    dropped: Dict[str, int] = {}
    order: List[str] = []
    functions = _safe(lambda: list(bv.functions), []) or []
    functions = functions[:MAX_FUNCTIONS]
    for index, func in enumerate(functions):
        if index % 256 == 0:
            if should_stop is not None and _safe(lambda: bool(should_stop()), False):
                break
            if progress is not None:
                _safe(lambda index=index: progress(index, len(functions)))
        found = _safe(lambda func=func: coclass_of(func))
        if found is None:
            continue
        coclass, identity = found
        if only_coclass is not None and coclass != only_coclass:
            continue
        members, truncated = method_members(bv, func, identity)
        if not members:
            continue
        name = str(_safe(lambda func=func: func.symbol.short_name) or _safe(lambda func=func: func.name) or "method")
        if coclass not in grouped:
            grouped[coclass] = []
            notes[coclass] = []
            dropped[coclass] = 0
            order.append(coclass)
        if len(grouped[coclass]) < MAX_METHODS:
            grouped[coclass].append({"name": name, "members": members})
            if truncated:
                notes[coclass].append(
                    f"{name}: member accesses capped at {MAX_MEMBERS_PER_METHOD} "
                    f"(at least {len(members)} recorded; some were not analysed)"
                )
        else:
            dropped[coclass] += 1
    scan = _Scan()
    for coclass in order:
        if dropped[coclass]:
            notes[coclass].append(
                f"kept {MAX_METHODS} of at least {MAX_METHODS + dropped[coclass]} methods; "
                f"the rest were not analysed"
            )
        scan.payloads.append(
            {"coclass": coclass, "threading_model": threading_model, "methods": grouped[coclass]}
        )
        scan.notes[coclass] = notes[coclass]
    return scan


def coclass_payloads(bv: Any, threading_model: str, should_stop: StopCheck = None) -> List[Dict[str, Any]]:
    """One ``bn_analysis`` payload per candidate coclass found in ``bv``.

    ``threading_model`` is the apartment model to assume for every coclass (the
    user supplies it; the research workflow supplies the registered value on the
    orchestrator path).
    """
    return _scan(bv, threading_model, should_stop).payloads


def analyze_view(bv: Any, threading_model: str, should_stop: StopCheck = None, progress: Progress = None,
                 only_coclass: Optional[str] = None) -> List[Report]:
    """Analyse every candidate coclass in ``bv`` (or only ``only_coclass``) and return a report for each.

    Any cap the collection hit (methods dropped at :data:`MAX_METHODS`, member
    accesses capped) is logged at warn level and appended to that coclass's
    report notes, so a large binary never yields a silently under-reported
    result.
    """
    scan = _scan(bv, threading_model, should_stop, progress, only_coclass)
    reports: List[Report] = []
    for payload in scan.payloads:
        report = analyze(payload)
        extra = tuple(scan.notes.get(payload["coclass"], ()))
        for note in extra:
            log_warn(f"{payload['coclass']}: {note}")
        if extra:
            report = replace(report, warnings=report.warnings + extra)
        reports.append(report)
    return reports
