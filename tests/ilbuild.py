"""Builders for fake Binary Ninja High Level IL, for the adapter tests.

A :class:`Coclass` wires a :class:`FakeBinaryView` with one or more methods
(functions whose first parameter is a pointer to the coclass) and lets each
method's High Level IL be built with the small :class:`HLIL` helper, so the
adapter can walk it exactly as it walks the real API.
"""

from __future__ import annotations

from typing import Any, List, Optional, Sequence

import binaryninja as bn

Op = bn.HighLevelILOperation
_EXPR = "HighLevelILInstruction"
_LIST = "List[HighLevelILInstruction]"


class HLIL:
    """Build fake HLIL nodes; :meth:`install` attaches a method body to a function."""

    def __init__(self, func: Any) -> None:
        self.func = func
        self.address = 0
        """Address given to every node built from now on (0: unknown)."""

    def _node(self, op: Any, operands: List, size: int = 0, address: Optional[int] = None) -> Any:
        return bn.FakeHLILInstruction(op, operands, size, self.address if address is None else address)

    def typed(self, node: Any, type_obj: Any) -> Any:
        """Give ``node`` an expression type (``expr_type``) and return it."""
        node.fake_expr_type = type_obj
        return node

    def var(self, variable: Any, size: int = 8) -> Any:
        return self._node(Op.HLIL_VAR, [("var", variable, "Variable")], size)

    def var_ssa(self, variable: Any, version: int = 1, size: int = 8) -> Any:
        return self._node(Op.HLIL_VAR_SSA, [("var", bn.SSAVariable(variable, version), "SSAVariable")], size)

    def const(self, value: int, size: int = 4) -> Any:
        return self._node(Op.HLIL_CONST, [("constant", value, "int")], size)

    def const_ptr(self, value: int, size: int = 8) -> Any:
        return self._node(Op.HLIL_CONST_PTR, [("constant", value, "int")], size)

    def deref_field(self, base: Any, offset: int, member_index: Optional[int] = None, size: int = 4) -> Any:
        return self._node(
            Op.HLIL_DEREF_FIELD,
            [("src", base, _EXPR), ("offset", offset, "int"), ("member_index", member_index, "Optional[int]")],
            size,
        )

    def struct_field(self, base: Any, offset: int, member_index: Optional[int] = None, size: int = 4) -> Any:
        return self._node(
            Op.HLIL_STRUCT_FIELD,
            [("src", base, _EXPR), ("offset", offset, "int"), ("member_index", member_index, "Optional[int]")],
            size,
        )

    def add(self, left: Any, right: Any, size: int = 4) -> Any:
        return self._node(Op.HLIL_ADD, [("left", left, _EXPR), ("right", right, _EXPR)], size)

    def deref(self, src: Any, size: int = 4) -> Any:
        return self._node(Op.HLIL_DEREF, [("src", src, _EXPR)], size)

    def deref_ssa(self, src: Any, memory: int = 1, size: int = 4) -> Any:
        return self._node(Op.HLIL_DEREF_SSA, [("src", src, _EXPR), ("src_memory", memory, "int")], size)

    def array_index(self, src: Any, index: Any, size: int = 8) -> Any:
        return self._node(Op.HLIL_ARRAY_INDEX, [("src", src, _EXPR), ("index", index, _EXPR)], size)

    def address_of(self, src: Any, size: int = 8) -> Any:
        return self._node(Op.HLIL_ADDRESS_OF, [("src", src, _EXPR)], size)

    def assign(self, dest: Any, src: Any) -> Any:
        return self._node(Op.HLIL_ASSIGN, [("dest", dest, _EXPR), ("src", src, _EXPR)])

    def call(self, target: Any, params: Sequence[Any] = ()) -> Any:
        return self._node(Op.HLIL_CALL, [("dest", target, _EXPR), ("params", list(params), _LIST)], 8)

    def ret(self, *values: Any) -> Any:
        return self._node(Op.HLIL_RET, [("src", list(values), _LIST)])

    def nop(self) -> Any:
        return self._node(Op.HLIL_NOP, [])

    def install(self, statements: Sequence[Any], *, ssa: bool = False) -> Any:
        """Attach ``statements`` as the function's HLIL body (optionally as its SSA form)."""
        body = list(statements)
        root = self._node(Op.HLIL_BLOCK, [("body", body, _LIST)])
        hlil = bn.FakeHLILFunction(self.func, root, body)
        if ssa:
            hlil._ssa = hlil
        self.func.set_hlil(hlil)
        return hlil


class Coclass:
    """A view with one coclass; add methods and build each method's body."""

    def __init__(self, name: str = "CSample", threading: str = "Both") -> None:
        self.bv = bn.FakeBinaryView(f"{name}.dll")
        self.name = name
        self.threading = threading
        self._next_addr = 0x401000
        self.pointer_type = bn.Type(bn.TypeClass.PointerTypeClass, 8, f"{name}*")

    def method(self, name: str, *, this_type: Any = None) -> Any:
        """Add a method whose first parameter is a pointer to the coclass; return (func, this_var, HLIL)."""
        addr = self._next_addr
        self._next_addr += 0x100
        func = self.bv.add_function(addr, name=name)
        this = func.add_variable("this", this_type if this_type is not None else self.pointer_type, parameter=True)
        return func, this, HLIL(func)

    def lock(self, name: str, addr: int) -> int:
        """Register a symbol so a call to ``addr`` resolves to the lock primitive ``name``."""
        self.bv.add_symbol(addr, name)
        return addr
