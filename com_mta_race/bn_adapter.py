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

Lock dominance here is a bounded heuristic: a stack of held locks over the High
Level IL in operand order, pushed by ``EnterCriticalSection`` /
``AcquireSRWLock*`` (and a short allowlist of ATL and C++ runtime lock
wrappers) and popped by the matching release calls.  Each access records the
lock it is under, so the core's rule applies: only an exclusive acquisition
protects a write, a shared (reader) SRW acquisition does not.  Precise
dominance (from a dominator tree) is supplied through the payload on the
orchestrator path; the limitation is documented in the README.  Every read of a
Binary Ninja object is guarded, so a malformed object is skipped rather than
breaking the command.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, List, Optional, Tuple

import binaryninja as bn

from .core.locks import ATOMIC, CRITICAL_SECTION, SRW_LOCK, classify_lock, is_acquiring_lock
from .core.model import MAX_ADDRESS, MAX_MEMBERS_PER_METHOD, MAX_METHODS, MAX_NAME_LENGTH, MAX_OFFSET, OP_LOAD, OP_STORE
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
_MAX_MEMBER_DEPTH = 64
"""Deepest chain of nested member expressions (``this->a.b[2].c``) followed."""

_CS_LOCK = "EnterCriticalSection"
_SRW_LOCK = "AcquireSRWLockExclusive"
#: Out-of-line ATL and C++ runtime lock wrappers that take or drop an exclusive
#: lock, by normalised name (see :func:`_wrapper_key`), with the canonical
#: primitive they stand for.  Only these exact names count: a generic ``::Lock``
#: match would also take ``CComObjectRootEx<CComSingleThreadModel>::Lock``, which
#: is a no-op.
_LOCK_WRAPPERS = {
    "ccomcriticalsection::lock": ("acquire", _CS_LOCK),
    "ccomcriticalsection::unlock": ("release", _CS_LOCK),
    "ccomautocriticalsection::lock": ("acquire", _CS_LOCK),
    "ccomautocriticalsection::unlock": ("release", _CS_LOCK),
    "ccomsafedeletecriticalsection::lock": ("acquire", _CS_LOCK),
    "ccomsafedeletecriticalsection::unlock": ("release", _CS_LOCK),
    "ccomobjectrootex<ccommultithreadmodel>::lock": ("acquire", _CS_LOCK),
    "ccomobjectrootex<ccommultithreadmodel>::unlock": ("release", _CS_LOCK),
    "_mtx_lock": ("acquire", _SRW_LOCK),
    "_mtx_unlock": ("release", _SRW_LOCK),
    "std::mutex::lock": ("acquire", _SRW_LOCK),
    "std::mutex::unlock": ("release", _SRW_LOCK),
}
#: Pointee type names of an untyped ``this`` pointer (``void*``, ``int64_t*``, ...).
_UNTYPED_POINTEES = frozenset({
    "void", "char", "signed char", "unsigned char", "wchar_t", "wchar16", "wchar32", "bool", "int", "unsigned int",
    "short", "unsigned short", "long", "unsigned long", "long long", "unsigned long long",
    "int8_t", "uint8_t", "int16_t", "uint16_t", "int32_t", "uint32_t", "int64_t", "uint64_t",
    "intptr_t", "uintptr_t", "size_t", "ssize_t", "float", "double",
})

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


def _wrapper_key(name: str) -> str:
    """``name`` normalised for the wrapper allowlist.

    Lower-cased, without ``class ``/``struct `` keywords, spaces, a parameter
    list, an ``__imp_`` import prefix or ``ATL::`` qualifiers, so
    ``ATL::CComObjectRootEx<class ATL::CComMultiThreadModel>::Lock`` and
    ``CComObjectRootEx<CComMultiThreadModel>::Lock`` compare equal.
    """
    text = name.lower().replace("class ", "").replace("struct ", "").replace(" ", "")
    text = text.split("(", 1)[0]
    if text.startswith("__imp_"):
        text = text[len("__imp_"):]
    return text.replace("atl::", "")


def _lock_call(name: str) -> Tuple[str, str]:
    """``(direction, lock name)`` for a call target name.

    ``direction`` is ``"acquire"``, ``"release"``, ``"atomic"`` or ``""``.  The
    lock name is what an access under the lock records: the call's own name for
    a Win32 primitive, or the primitive a recognised wrapper stands for.  An
    acquire whose name the core does not accept as an acquiring call
    (``CCriticalSection::Enter``, ``CSRWLock::AcquireExclusive``) is recorded
    without a name, so the core trusts ``dominated_by_lock``; a shared (reader)
    SRW acquisition keeps its name, so the core still rejects it.
    """
    if not isinstance(name, str) or not name:
        return "", ""
    wrapper = _LOCK_WRAPPERS.get(_wrapper_key(name))
    if wrapper is not None:
        return wrapper
    direction = _lock_direction(name)
    if direction == "acquire" and not is_acquiring_lock(name) and _lock_family(name) != _SRW_SHARED:
        return direction, ""
    return direction, (name[:MAX_NAME_LENGTH] if direction in ("acquire", "release") else "")


_SRW_SHARED = "srw_shared"
_SRW_EXCLUSIVE = "srw_exclusive"


def _lock_family(name: str) -> str:
    """The lock family a lock call takes or drops, so a release can find its acquire.

    ``"critical_section"``, ``"srw_shared"``, ``"srw_exclusive"`` or ``""``.  A
    recognised wrapper counts as the primitive it stands for.
    """
    if not isinstance(name, str) or not name:
        return ""
    wrapper = _LOCK_WRAPPERS.get(_wrapper_key(name))
    canonical = wrapper[1] if wrapper is not None else name
    category = classify_lock(canonical)
    if category == CRITICAL_SECTION:
        return CRITICAL_SECTION
    if category == SRW_LOCK:
        return _SRW_SHARED if "shared" in canonical.lower() else _SRW_EXCLUSIVE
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
    held: List[Tuple[str, str]] = field(default_factory=list)
    """``(lock family, lock name)`` of the locks held at this point of the walk, innermost last.

    An empty name is an exclusive acquire the core cannot name (a custom wrapper).
    """
    seq: int = 0
    nodes: int = 0
    truncated: bool = False

    def acquire(self, family: str, name: str) -> None:
        self.held.append((family, name))

    def release(self, family: str) -> None:
        """Drop the most recent held lock of ``family``, else the innermost one."""
        for index in range(len(self.held) - 1, -1, -1):
            if family and self.held[index][0] == family:
                del self.held[index]
                return
        if self.held:
            self.held.pop()

    def lock(self) -> str:
        """The lock an access here is under: an exclusive one when any is held, else the innermost.

        An unnamed exclusive lock gives ``""``, so the access records no name and
        the core trusts ``dominated_by_lock``.
        """
        for _family, name in reversed(self.held):
            if not name or is_acquiring_lock(name):
                return name
        return self.held[-1][1] if self.held else ""

    def record(self, offset: int, is_store: bool, atomic: bool, address: Optional[int] = None) -> None:
        if len(self.members) >= MAX_MEMBERS_PER_METHOD:
            self.truncated = True
            return
        member: Dict[str, Any] = {
            "offset": offset,
            "op": OP_STORE if is_store else OP_LOAD,
            "dominated_by_lock": bool(self.held),
            "atomic": atomic,
            "seq": self.seq,
        }
        lock = self.lock()
        if lock:
            member["lock"] = lock
        if address is not None:
            member["address"] = address
        self.members.append(member)
        self.seq += 1


def _const_offset(expr: Any) -> Optional[int]:
    """The non-negative integer value of a constant expression, or None."""
    if not _is_expr(expr) or _op(expr) not in _OFFSET_CONST_OPS:
        return None
    value = _safe(lambda: expr.constant)
    return value if _is_int(value) and 0 <= value <= MAX_OFFSET else None


def _is_array(expr: Any) -> bool:
    """True when ``expr``'s type is an array (an embedded array member, not a pointer)."""
    return _safe(lambda: expr.expr_type.type_class.name == "ArrayTypeClass", False) is True


def _nested_offset(src: Any, identity: Tuple[int, int, int], depth: int) -> Optional[int]:
    """The offset of an embedded member value ``src`` inside ``this`` (``this->inner``), or None."""
    if depth >= _MAX_MEMBER_DEPTH or not _is_expr(src):
        return None
    return _this_offset(src, _op(src), identity, depth + 1)


def _this_offset(expr: Any, op: str, identity: Tuple[int, int, int], depth: int = 0) -> Optional[int]:
    """The ``this`` member offset that ``expr`` accesses, or None when it is not a member access.

    Typed ``this`` gives ``this->field`` (DEREF_FIELD / STRUCT_FIELD); an untyped
    ``this`` (``void*``, ``int64_t*``) gives ``*this``, ``*(this + CONST)`` and
    ``this[CONST]`` (scaled by the element size), which are recognised too.
    A member of an embedded struct (``this->inner.x``, a STRUCT_FIELD over a
    member) and a constant index into an embedded array (``this->arr[2]``, an
    ARRAY_INDEX over an array-typed member) add their offset to the member's.
    A member reached through a pointer (``this->p->x``) is never followed.
    """
    if op in _FIELD_OPS:
        offset = _safe(lambda: expr.offset)
        if not _is_int(offset):
            return None
        src = _safe(lambda: expr.src)
        if _base_is(src, identity):
            return offset
        if op != "STRUCT_FIELD":
            return None  # DEREF_FIELD reads through a pointer
        base = _nested_offset(src, identity, depth)
        if base is None or offset < 0 or base + offset > MAX_OFFSET:
            return None
        return base + offset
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
        src = _safe(lambda: expr.src)
        if _base_is(src, identity):
            base = 0
        elif _is_array(src):
            base = _nested_offset(src, identity, depth)
            if base is None:
                return None
        else:
            return None
        index = _const_offset(_safe(lambda: expr.index))
        size = _safe(lambda: expr.size)
        if index is None or not _is_int(size) or size <= 0:
            return None
        offset = base + index * size
        return offset if offset <= MAX_OFFSET else None
    return None


def _roots(func: Any) -> List[Any]:
    """The top-level High Level IL statements of ``func``, or ``[]``.

    The plain form is read first; SSA form is generated only as a fallback when
    the plain form yields nothing, so a scan does not force SSA construction for
    every function in the view (the walk handles both forms alike).
    """
    hlil = _safe(lambda: func.hlil)
    if hlil is None:
        return []
    forms = (lambda: hlil, lambda: hlil.ssa_form)
    for read in forms:
        form = _safe(read)
        if form is None:
            continue
        statements = _safe(lambda form=form: list(form.instructions))
        if statements:
            return statements
        root = _safe(lambda form=form: form.root)
        if root is not None:
            return [root]
    return []


def _access_address(expr: Any) -> Optional[int]:
    """The instruction address of a member access, or None (an address of 0 counts as unknown)."""
    address = _safe(lambda: expr.address)
    if _is_int(address) and 0 < address <= MAX_ADDRESS:
        return address
    return None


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
                callee = _call_name(bv, _safe(lambda expr=expr: expr.dest))
                direction, lock = _lock_call(callee)
                if direction == "acquire":
                    walk.acquire(_lock_family(callee), lock)
                elif direction == "release":
                    walk.release(_lock_family(callee))
                elif direction == "atomic":
                    interlocked = True
            offset = _this_offset(expr, op, identity)
            children = _ordered_children(expr, op)
            if offset is not None:
                address = _access_address(expr)
                if parent == "ADDRESS_OF":
                    if atomic:
                        walk.record(offset, True, True, address)
                else:
                    walk.record(offset, role == "dest", atomic, address)
                # The embedded member a nested access goes through (``this->inner``
                # in ``this->inner.x``) is part of this access, not a separate read.
                children = [(crole, child) for crole, child in children
                            if crole != "src" or _this_offset(child, _op(child), identity) is None]
            for crole, child in reversed(children):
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


def _is_untyped(type_text: str) -> bool:
    """True when a pointer type's text names no class (``void*``, ``int64_t*``, ``char const*``, ``void* const``).

    Pointer stars and ``const``/``volatile`` qualifiers are stripped repeatedly,
    so a qualifier after the star does not hide the pointee.
    """
    text = type_text
    while True:
        stripped = text.strip().rstrip("*").strip()
        stripped = " ".join(word for word in stripped.split() if word not in ("const", "volatile"))
        if stripped == text:
            return text in _UNTYPED_POINTEES
        text = stripped


def _class_qualifier(name: str) -> str:
    """The class part of a qualified method name (``CFoo::Method`` -> ``CFoo``), or ``""``.

    Splits at the last ``::`` outside template arguments and before any
    parameter list, so ``ATL::CComObject<CFoo>::AddRef`` gives
    ``ATL::CComObject<CFoo>``.  A return type, calling convention or access
    specifier before the class (``void __cdecl CFoo::Bar(void)``) is dropped:
    only the text after the last space outside template arguments and outside
    MSVC quoted scopes (```anonymous namespace'``) is kept.
    """
    angle = 0
    split = -1
    index = 0
    while index < len(name):
        char = name[index]
        if char == "<":
            angle += 1
        elif char == ">":
            angle = max(0, angle - 1)
        elif char == "(" and angle == 0:
            break
        elif char == ":" and angle == 0 and name.startswith("::", index):
            split = index
            index += 2
            continue
        index += 1
    if split <= 0:
        return ""
    prefix = name[:split].strip()
    angle = 0
    quote = 0
    start = 0
    for index, char in enumerate(prefix):
        if char == "<":
            angle += 1
        elif char == ">":
            angle = max(0, angle - 1)
        elif char == "`":
            quote += 1
        elif char == "'" and quote:
            quote -= 1
        elif char.isspace() and angle == 0 and quote == 0:
            start = index + 1
    return prefix[start:]


def _symbol_class(func: Any) -> str:
    """The class qualifier of ``func``'s symbol name (from a PDB or demangled export), or ``""``."""
    for read in (lambda: func.symbol.short_name, lambda: func.name):
        name = _safe(read)
        if isinstance(name, str) and name:
            qualifier = _class_qualifier(name)
            if qualifier:
                return qualifier
    return ""


def coclass_of(func: Any) -> Optional[Tuple[str, Tuple[int, int, int]]]:
    """``(coclass name, this identity)`` when ``func`` is a method (first param a pointer), else None.

    Methods are grouped by the type of ``this``.  When ``this`` is untyped
    (``void*``, ``int64_t*``, as in a stripped or PDB-only binary), the class
    qualifier of the function's symbol name (``CFoo::Method`` -> ``CFoo``) is
    used instead when there is one, so unrelated classes do not collapse into
    one ``void`` group.
    """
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
    if _is_untyped(text):
        qualifier = _symbol_class(func)
        if qualifier:
            return qualifier, identity
    return _coclass_name(text), identity


@dataclass
class _Scan:
    """Grouped coclass payloads and the truncation notes raised while collecting them."""

    payloads: List[Dict[str, Any]] = field(default_factory=list)
    notes: Dict[str, List[str]] = field(default_factory=dict)
    view_notes: List[str] = field(default_factory=list)
    """Notes that apply to every coclass of the view (functions left unscanned)."""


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
    view_notes: List[str] = []
    if len(functions) > MAX_FUNCTIONS:
        note = (
            f"scanned {MAX_FUNCTIONS} of at least {len(functions)} functions; "
            f"the rest were not analysed"
        )
        log_warn(note)
        view_notes.append(note)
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
                notes[coclass].append(_truncation_note(name, members))
        else:
            dropped[coclass] += 1
    scan = _Scan(view_notes=view_notes)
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


def _truncation_note(name: str, members: List[Dict[str, Any]]) -> str:
    """The note for a method whose walk stopped early, naming the cap that stopped it."""
    if len(members) >= MAX_MEMBERS_PER_METHOD:
        return (
            f"{name}: member accesses capped at {MAX_MEMBERS_PER_METHOD} "
            f"(at least {len(members)} recorded; some were not analysed)"
        )
    return (
        f"{name}: IL walk capped at {MAX_NODES_PER_METHOD} nodes "
        f"(at least {len(members)} member accesses recorded; the rest of the method was not analysed)"
    )


def coclass_payloads(bv: Any, threading_model: str, should_stop: StopCheck = None) -> List[Dict[str, Any]]:
    """One ``bn_analysis`` payload per candidate coclass found in ``bv``.

    ``threading_model`` is the apartment model to assume for every coclass (the
    user picks it in the prompt or the setting; a headless caller can pass the
    registered value instead).
    """
    return _scan(bv, threading_model, should_stop).payloads


def analyze_view(bv: Any, threading_model: str, should_stop: StopCheck = None, progress: Progress = None,
                 only_coclass: Optional[str] = None, view_notes: Optional[List[str]] = None) -> List[Report]:
    """Analyse every candidate coclass in ``bv`` (or only ``only_coclass``) and return a report for each.

    Any cap the collection hit (methods dropped at :data:`MAX_METHODS`, member
    accesses capped) is logged at warn level and appended to that coclass's
    report notes, so a large binary never yields a silently under-reported
    result.  A note about the whole view (functions left unscanned at
    :data:`MAX_FUNCTIONS`) is appended to every report, unless the caller
    passes a ``view_notes`` list: then it is added to that list instead, so the
    caller can show it once, also when no coclass was found.
    """
    scan = _scan(bv, threading_model, should_stop, progress, only_coclass)
    shared: Tuple[str, ...] = tuple(scan.view_notes)
    if view_notes is not None:
        view_notes.extend(shared)
        shared = ()
    reports: List[Report] = []
    for payload in scan.payloads:
        report = analyze(payload)
        notes = tuple(scan.notes.get(payload["coclass"], ()))
        for note in notes:
            log_warn(f"{payload['coclass']}: {note}")
        extra = shared + notes
        if extra:
            report = replace(report, warnings=report.warnings + extra)
        reports.append(report)
    return reports
