"""A small, inspectable stand-in for the parts of the Binary Ninja API that this plugin uses.

Names, signatures and enum values follow the real ``binaryninja`` module (see
``tests/test_api_conformance.py``, which checks them against an installed Binary Ninja
when one is found).  The stand-in is written for this project: it reproduces only that
public interface of the Binary Ninja Python API (Vector35/binaryninja-api, MIT license)
and contains no Binary Ninja code or messages.  Everything records what happened (registered commands, settings,
log messages, prompts, forms, message boxes) so tests can assert on it, and
:func:`reset` forgets all of it.

High Level IL is modelled by :class:`FakeHLILInstruction` (an operation, named operands
and the scalar fields the plugin reads) and :class:`FakeHLILFunction`; build trees with
``tests/hlil_builder.py``.  Types cover integers, pointers, enumerations (with
builders, named references and Binary Ninja's member value conversion) and changes to
views and functions go through an undo journal like the real undo actions.

Script prompt answers with :func:`queue_answers`; a queued exception is raised instead
of returned.  ``get_form_input`` takes one queued answer per form (see its docstring).
"""

from __future__ import annotations

import contextlib
import enum
import json
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

FAKE = True


# ---------------------------------------------------------------------- enums


class MessageBoxButtonSet(enum.IntEnum):
    OKButtonSet = 0
    YesNoButtonSet = 1
    YesNoCancelButtonSet = 2


class MessageBoxIcon(enum.IntEnum):
    InformationIcon = 0
    QuestionIcon = 1
    WarningIcon = 2
    ErrorIcon = 3


class MessageBoxButtonResult(enum.IntEnum):
    NoButton = 0
    YesButton = 1
    OKButton = 2
    CancelButton = 3


class SettingsScope(enum.IntFlag):
    SettingsInvalidScope = 0
    SettingsAutoScope = 1
    SettingsDefaultScope = 2
    SettingsUserScope = 4
    SettingsProjectScope = 8
    SettingsResourceScope = 16


class PluginCommandType(enum.IntEnum):
    DefaultPluginCommand = 0
    AddressPluginCommand = 1
    RangePluginCommand = 2
    FunctionPluginCommand = 3
    LowLevelILFunctionPluginCommand = 4
    LowLevelILInstructionPluginCommand = 5
    MediumLevelILFunctionPluginCommand = 6
    MediumLevelILInstructionPluginCommand = 7
    HighLevelILFunctionPluginCommand = 8
    HighLevelILInstructionPluginCommand = 9
    ProjectPluginCommand = 10
    GlobalPluginCommand = 11


class TypeClass(enum.IntEnum):
    VoidTypeClass = 0
    BoolTypeClass = 1
    IntegerTypeClass = 2
    FloatTypeClass = 3
    StructureTypeClass = 4
    EnumerationTypeClass = 5
    PointerTypeClass = 6
    ArrayTypeClass = 7
    FunctionTypeClass = 8
    VarArgsTypeClass = 9
    ValueTypeClass = 10
    NamedTypeReferenceClass = 11
    WideCharTypeClass = 12
    FragmentTypeClass = 13


class VariableSourceType(enum.IntEnum):
    StackVariableSourceType = 0
    RegisterVariableSourceType = 1
    FlagVariableSourceType = 2
    CompositeReturnValueSourceType = 3
    CompositeParameterSourceType = 4


class NamedTypeReferenceClass(enum.IntEnum):
    UnknownNamedTypeClass = 0
    TypedefNamedTypeClass = 1
    ClassNamedTypeClass = 2
    StructNamedTypeClass = 3
    UnionNamedTypeClass = 4
    EnumNamedTypeClass = 5


class FunctionGraphType(enum.IntEnum):
    InvalidILViewType = -1
    NormalFunctionGraph = 0
    LowLevelILFunctionGraph = 1
    LiftedILFunctionGraph = 2
    LowLevelILSSAFormFunctionGraph = 3
    MediumLevelILFunctionGraph = 4
    MediumLevelILSSAFormFunctionGraph = 5
    MappedMediumLevelILFunctionGraph = 6
    MappedMediumLevelILSSAFormFunctionGraph = 7
    HighLevelILFunctionGraph = 8
    HighLevelILSSAFormFunctionGraph = 9
    HighLevelLanguageRepresentationFunctionGraph = 10


class HighLevelILOperation(enum.IntEnum):
    HLIL_NOP = 0
    HLIL_BLOCK = 1
    HLIL_IF = 2
    HLIL_WHILE = 3
    HLIL_DO_WHILE = 4
    HLIL_FOR = 5
    HLIL_SWITCH = 6
    HLIL_CASE = 7
    HLIL_BREAK = 8
    HLIL_CONTINUE = 9
    HLIL_JUMP = 10
    HLIL_RET = 11
    HLIL_NORET = 12
    HLIL_GOTO = 13
    HLIL_LABEL = 14
    HLIL_VAR_DECLARE = 15
    HLIL_VAR_INIT = 16
    HLIL_ASSIGN = 17
    HLIL_ASSIGN_UNPACK = 18
    HLIL_FORCE_VER = 19
    HLIL_ASSERT = 20
    HLIL_VAR = 21
    HLIL_STRUCT_FIELD = 22
    HLIL_ARRAY_INDEX = 23
    HLIL_SPLIT = 24
    HLIL_DEREF = 25
    HLIL_DEREF_FIELD = 26
    HLIL_ADDRESS_OF = 27
    HLIL_PASS_BY_REF = 28
    HLIL_RETURN_BY_REF = 29
    HLIL_CONST = 30
    HLIL_CONST_DATA = 31
    HLIL_CONST_PTR = 32
    HLIL_EXTERN_PTR = 33
    HLIL_FLOAT_CONST = 34
    HLIL_IMPORT = 35
    HLIL_ADD = 36
    HLIL_ADC = 37
    HLIL_SUB = 38
    HLIL_SBB = 39
    HLIL_AND = 40
    HLIL_OR = 41
    HLIL_XOR = 42
    HLIL_LSL = 43
    HLIL_LSR = 44
    HLIL_ASR = 45
    HLIL_ROL = 46
    HLIL_RLC = 47
    HLIL_ROR = 48
    HLIL_RRC = 49
    HLIL_MUL = 50
    HLIL_MULU_DP = 51
    HLIL_MULS_DP = 52
    HLIL_DIVU = 53
    HLIL_DIVU_DP = 54
    HLIL_DIVS = 55
    HLIL_DIVS_DP = 56
    HLIL_MODU = 57
    HLIL_MODU_DP = 58
    HLIL_MODS = 59
    HLIL_MODS_DP = 60
    HLIL_NEG = 61
    HLIL_NOT = 62
    HLIL_SX = 63
    HLIL_ZX = 64
    HLIL_LOW_PART = 65
    HLIL_CALL = 66
    HLIL_CMP_E = 67
    HLIL_CMP_NE = 68
    HLIL_CMP_SLT = 69
    HLIL_CMP_ULT = 70
    HLIL_CMP_SLE = 71
    HLIL_CMP_ULE = 72
    HLIL_CMP_SGE = 73
    HLIL_CMP_UGE = 74
    HLIL_CMP_SGT = 75
    HLIL_CMP_UGT = 76
    HLIL_TEST_BIT = 77
    HLIL_BOOL_TO_INT = 78
    HLIL_ADD_OVERFLOW = 79
    HLIL_SYSCALL = 80
    HLIL_TAILCALL = 81
    HLIL_INTRINSIC = 82
    HLIL_BP = 83
    HLIL_TRAP = 84
    HLIL_UNDEF = 85
    HLIL_UNIMPL = 86
    HLIL_UNIMPL_MEM = 87
    HLIL_STRUCT_INIT = 88
    HLIL_STRUCT_INIT_FIELD = 89
    HLIL_FADD = 90
    HLIL_FSUB = 91
    HLIL_FMUL = 92
    HLIL_FDIV = 93
    HLIL_FSQRT = 94
    HLIL_FNEG = 95
    HLIL_FABS = 96
    HLIL_FLOAT_TO_INT = 97
    HLIL_INT_TO_FLOAT = 98
    HLIL_FLOAT_CONV = 99
    HLIL_ROUND_TO_INT = 100
    HLIL_FLOOR = 101
    HLIL_CEIL = 102
    HLIL_FTRUNC = 103
    HLIL_FCMP_E = 104
    HLIL_FCMP_NE = 105
    HLIL_FCMP_LT = 106
    HLIL_FCMP_LE = 107
    HLIL_FCMP_GE = 108
    HLIL_FCMP_GT = 109
    HLIL_FCMP_O = 110
    HLIL_FCMP_UO = 111
    HLIL_UNREACHABLE = 112
    HLIL_WHILE_SSA = 113
    HLIL_DO_WHILE_SSA = 114
    HLIL_FOR_SSA = 115
    HLIL_VAR_INIT_SSA = 116
    HLIL_ASSIGN_MEM_SSA = 117
    HLIL_ASSIGN_UNPACK_MEM_SSA = 118
    HLIL_FORCE_VER_SSA = 119
    HLIL_ASSERT_SSA = 120
    HLIL_VAR_SSA = 121
    HLIL_VAR_SSA_PARTIAL = 122
    HLIL_ARRAY_INDEX_SSA = 123
    HLIL_DEREF_SSA = 124
    HLIL_DEREF_FIELD_SSA = 125
    HLIL_CALL_SSA = 126
    HLIL_SYSCALL_SSA = 127
    HLIL_INTRINSIC_SSA = 128
    HLIL_VAR_PHI = 129
    HLIL_MEM_PHI = 130
    HLIL_BSWAP = 131
    HLIL_POPCNT = 132
    HLIL_CLZ = 133
    HLIL_CTZ = 134
    HLIL_RBIT = 135
    HLIL_CLS = 136
    HLIL_MINS = 137
    HLIL_MAXS = 138
    HLIL_MINU = 139
    HLIL_MAXU = 140
    HLIL_ABS = 141


# -------------------------------------------------------------------- logging

log_messages: List[Tuple[str, str, str]] = []
"""``(level, logger name, text)`` for every message logged."""


def _log(level: str, text: Any, logger: str = "") -> None:
    log_messages.append((level, str(logger), str(text)))


def log_debug(text: Any, logger: str = "") -> None:
    _log("debug", text, logger)


def log_info(text: Any, logger: str = "") -> None:
    _log("info", text, logger)


def log_warn(text: Any, logger: str = "") -> None:
    _log("warn", text, logger)


def log_error(text: Any, logger: str = "") -> None:
    _log("error", text, logger)


def log_alert(text: Any, logger: str = "") -> None:
    _log("alert", text, logger)


def logs(level: Optional[str] = None, contains: str = "") -> List[str]:
    """Texts of the logged messages, filtered by level and substring."""
    return [text for lvl, _, text in log_messages if (level is None or lvl == level) and contains in text]


# ----------------------------------------------------------- UI and threads

_state: Dict[str, Any] = {"ui": True, "main_thread_error": None}
main_thread_calls: List[Callable[[], Any]] = []
markdown_reports: List[Tuple[str, str, str]] = []
"""``(title, contents, plaintext)`` for every markdown report shown through a view."""


def core_ui_enabled() -> bool:
    return bool(_state["ui"])


def set_ui_enabled(value: bool) -> None:
    """Test hook: what ``core_ui_enabled()`` returns."""
    _state["ui"] = bool(value)


def fail_main_thread(error: Optional[BaseException]) -> None:
    """Test hook: make ``execute_on_main_thread_and_wait`` raise ``error`` (None: work again)."""
    _state["main_thread_error"] = error


def execute_on_main_thread(func: Callable[[], Any]) -> None:
    main_thread_calls.append(func)
    func()


def execute_on_main_thread_and_wait(func: Callable[[], Any]) -> None:
    if _state["main_thread_error"] is not None:
        raise _state["main_thread_error"]
    main_thread_calls.append(func)
    func()


def is_main_thread() -> bool:
    return True


# ------------------------------------------------------------- PluginCommand


class PluginCommand:
    """Records every registration in ``PluginCommand.registered``."""

    registered: List[Dict[str, Any]] = []

    @classmethod
    def _record(
        cls,
        kind: str,
        command_type: PluginCommandType,
        name: str,
        description: str,
        action: Callable[..., Any],
        is_valid: Optional[Callable[..., bool]],
    ) -> None:
        if not isinstance(name, str) or not name:
            raise TypeError("name must be a non-empty str")
        if not isinstance(description, str):
            raise TypeError("description must be a str")
        if not callable(action):
            raise TypeError("action must be callable")
        if is_valid is not None and not callable(is_valid):
            raise TypeError("is_valid must be callable or None")
        cls.registered.append(
            {"kind": kind, "type": command_type, "name": name, "description": description, "action": action, "is_valid": is_valid}
        )

    @classmethod
    def register(cls, name: str, description: str, action: Callable[..., Any], is_valid: Any = None) -> None:
        cls._record("view", PluginCommandType.DefaultPluginCommand, name, description, action, is_valid)

    @classmethod
    def register_for_address(cls, name: str, description: str, action: Callable[..., Any], is_valid: Any = None) -> None:
        cls._record("address", PluginCommandType.AddressPluginCommand, name, description, action, is_valid)

    @classmethod
    def register_for_function(cls, name: str, description: str, action: Callable[..., Any], is_valid: Any = None) -> None:
        cls._record("function", PluginCommandType.FunctionPluginCommand, name, description, action, is_valid)

    @classmethod
    def register_for_high_level_il_instruction(
        cls, name: str, description: str, action: Callable[..., Any], is_valid: Any = None
    ) -> None:
        cls._record(
            "hlil_instruction", PluginCommandType.HighLevelILInstructionPluginCommand, name, description, action, is_valid
        )

    @classmethod
    def names(cls) -> List[str]:
        return [entry["name"] for entry in cls.registered]

    @classmethod
    def find(cls, name: str, kind: Optional[str] = None) -> Dict[str, Any]:
        for entry in cls.registered:
            if entry["name"] == name and (kind is None or entry["kind"] == kind):
                return entry
        raise KeyError(name)

    @classmethod
    def invoke(cls, name: str, *context: Any) -> bool:
        """Run a command the way the UI does: only when ``is_valid`` accepts the context."""
        entry = cls.find(name)
        if entry["is_valid"] is not None and not entry["is_valid"](*context):
            return False
        entry["action"](*context)
        return True

    @classmethod
    def _clear(cls) -> None:
        cls.registered.clear()


# ------------------------------------------------------------------ Settings


class Settings:
    """Dict-backed settings shared by every instance, like the default schema."""

    groups: Dict[str, str] = {}
    schema: Dict[str, Dict[str, Any]] = {}
    values: Dict[str, Any] = {}
    _TYPES = ("array", "boolean", "number", "string", "object")

    def __init__(self, instance_id: str = "default") -> None:
        self.instance_id = instance_id

    def register_group(self, group: str, title: str) -> bool:
        if not isinstance(group, str) or not group or not isinstance(title, str):
            return False
        Settings.groups[group] = title
        return True

    def register_setting(self, key: str, properties: str) -> bool:
        if not isinstance(key, str) or "." not in key or key in Settings.schema:
            return False
        if key.split(".", 1)[0] not in Settings.groups:
            return False
        try:
            parsed = json.loads(properties)
        except (TypeError, ValueError):
            return False
        if not isinstance(parsed, dict) or not all(isinstance(parsed.get(f), str) for f in ("title", "type", "description")):
            return False
        if parsed["type"] not in self._TYPES:
            return False
        default = parsed.get("default")
        expected = {"boolean": bool, "string": str, "number": (int, float), "array": list, "object": dict}[parsed["type"]]
        if "default" in parsed and (not isinstance(default, expected) or (parsed["type"] == "number" and isinstance(default, bool))):
            return False
        Settings.schema[key] = parsed
        return True

    def contains(self, key: str) -> bool:
        return key in Settings.schema

    def _get(self, key: str, fallback: Any) -> Any:
        if key in Settings.values:
            return Settings.values[key]
        if key in Settings.schema:
            return Settings.schema[key].get("default", fallback)
        return fallback

    def _set(self, key: str, kind: str, value: Any) -> bool:
        if key not in Settings.schema or Settings.schema[key]["type"] != kind:
            return False
        Settings.values[key] = value
        return True

    def get_bool(self, key: str, resource: Any = None) -> bool:
        return bool(self._get(key, False))

    def get_string(self, key: str, resource: Any = None) -> str:
        return str(self._get(key, ""))

    def set_bool(self, key: str, value: bool, resource: Any = None, scope: Any = SettingsScope.SettingsAutoScope) -> bool:
        return self._set(key, "boolean", bool(value))

    def set_string(self, key: str, value: str, resource: Any = None, scope: Any = SettingsScope.SettingsAutoScope) -> bool:
        return self._set(key, "string", str(value))

    @classmethod
    def _clear(cls) -> None:
        cls.groups.clear()
        cls.schema.clear()
        cls.values.clear()


# ----------------------------------------------------------- background tasks


class BackgroundTask:
    def __init__(self, initial_progress_text: str = "", can_cancel: bool = False) -> None:
        self.progress_texts: List[str] = []
        """Test helper: every progress text the task showed, the initial one first."""
        self.progress = initial_progress_text
        self.can_cancel = can_cancel
        self.cancelled = False
        self.finished = False

    @property
    def progress(self) -> str:
        return self.progress_texts[-1] if self.progress_texts else ""

    @progress.setter
    def progress(self, value: str) -> None:
        self.progress_texts.append(str(value))

    def cancel(self) -> None:
        self.cancelled = True

    def finish(self) -> None:
        self.finished = True


class BackgroundTaskThread(BackgroundTask):
    """``start()`` runs ``run()`` synchronously so tests stay deterministic."""

    started: List["BackgroundTaskThread"] = []

    def __init__(self, initial_progress_text: str = "", can_cancel: bool = False) -> None:
        BackgroundTask.__init__(self, initial_progress_text, can_cancel)

    def run(self) -> None:
        pass

    def start(self) -> None:
        BackgroundTaskThread.started.append(self)
        self.run()

    def join(self, timeout: Any = None) -> None:
        pass


# --------------------------------------------------------------- interaction

_answers: Dict[str, List[Any]] = {}
interaction_calls: List[Tuple[str, Tuple[Any, ...]]] = []
message_boxes: List[Dict[str, Any]] = []


def queue_answers(function_name: str, *values: Any) -> None:
    """Script the next return values of an interaction function."""
    _answers.setdefault(function_name, []).extend(values)


def _answer(function_name: str, default: Any = None) -> Any:
    queue = _answers.get(function_name)
    value = queue.pop(0) if queue else default
    if isinstance(value, BaseException):
        raise value
    return value


def get_choice_input(prompt: str, title: str, choices: List[str]) -> Optional[int]:
    for choice in choices:
        choice.encode("charmap")  # the real function encodes every choice with the 'charmap' codec
    interaction_calls.append(("get_choice_input", (prompt, title, list(choices))))
    return _answer("get_choice_input")


def show_message_box(
    title: str,
    text: str,
    buttons: MessageBoxButtonSet = MessageBoxButtonSet.OKButtonSet,
    icon: MessageBoxIcon = MessageBoxIcon.InformationIcon,
) -> MessageBoxButtonResult:
    message_boxes.append({"title": title, "text": text, "buttons": buttons, "icon": icon})
    return _answer("show_message_box", MessageBoxButtonResult.OKButton)


class LabelField:
    def __init__(self, text: str) -> None:
        self.text = text


class SeparatorField:
    pass


class _InputField:
    """The shared shape of the input fields: ``prompt``, ``default`` and ``result``."""

    def __init__(self, prompt: str, default: Any = None) -> None:
        self.prompt = prompt
        self.default = default
        self.result: Any = None

    def _accept(self, value: Any) -> Any:
        if not isinstance(value, str):
            raise TypeError(f"{type(self).__name__} answers must be str, not {type(value).__name__}")
        return value

    def _default_result(self) -> Any:
        return "" if self.default is None else self.default


class TextLineField(_InputField):
    pass


class MultilineTextField(_InputField):
    pass


class ChoiceField(_InputField):
    def __init__(self, prompt: str, choices: List[str], default: Optional[int] = None) -> None:
        _InputField.__init__(self, prompt, default)
        for choice in choices:
            choice.encode("charmap")  # like the real field
        self.choices = list(choices)

    def _accept(self, value: Any) -> Any:
        if type(value) is not int or not 0 <= value < len(self.choices):
            raise ValueError(f"ChoiceField answers must be an index below {len(self.choices)}")
        return value

    def _default_result(self) -> Any:
        return 0 if self.default is None else self.default


class CheckboxField(_InputField):
    def __init__(self, prompt: str, default: Optional[bool]) -> None:
        _InputField.__init__(self, prompt, default)

    def _accept(self, value: Any) -> Any:
        if type(value) is not bool:
            raise TypeError("CheckboxField answers must be bool")
        return value

    def _default_result(self) -> Any:
        return bool(self.default)


forms: List[Dict[str, Any]] = []
"""Every form shown: ``{"title", "fields"}`` (the field objects, after the answer was applied)."""


def get_form_input(fields: List[Any], title: str) -> bool:
    """Script the answer with ``queue_answers("get_form_input", answer)``.

    The answer is ``True`` (accept every default), ``False``/``None`` (cancel), a
    list with one value per input field (``...`` keeps a field's default), a dict
    mapping prompts to values, or a callable that receives the fields and returns one
    of those.  Like the real API, results are set on the fields and the call returns
    whether the user submitted the form.
    """
    for item in fields:
        if not (item is None or isinstance(item, (str, LabelField, SeparatorField, _InputField))):
            raise TypeError(f"get_form_input does not support {type(item).__name__}")
    inputs = [item for item in fields if isinstance(item, _InputField)]
    interaction_calls.append(("get_form_input", (title, [getattr(item, "prompt", item) for item in fields])))
    answer = _answer("get_form_input", False)
    if callable(answer):
        answer = answer(list(fields))
    forms.append({"title": title, "fields": list(fields)})
    if answer is False or answer is None:
        return False
    if answer is True:
        values: List[Any] = [...] * len(inputs)
    elif isinstance(answer, dict):
        unknown = set(answer) - {item.prompt for item in inputs}
        if unknown:
            raise KeyError(f"the form has no fields {sorted(unknown)}")
        values = [answer.get(item.prompt, ...) for item in inputs]
    elif isinstance(answer, (list, tuple)):
        if len(answer) != len(inputs):
            raise ValueError(f"the form has {len(inputs)} input fields, but {len(answer)} answers were queued")
        values = list(answer)
    else:
        raise TypeError("a form answer must be True, False, None, a list, a dict or a callable")
    for item, value in zip(inputs, values):
        item.result = item._default_result() if value is ... else item._accept(value)
    return True


# ---------------------------------------------------------------------- types


@dataclass(frozen=True)
class BoolWithConfidence:
    value: bool
    confidence: int = 255

    def __bool__(self) -> bool:
        return self.value


@dataclass(frozen=True)
class EnumerationMember:
    name: str
    value: Optional[int] = None


class QualifiedName:
    """``binaryninja.types.QualifiedName``: a list of name components joined with ``::``.

    As in the real API a ``str`` becomes ONE component, so ``QualifiedName("Foo::Color")``
    is not ``QualifiedName(["Foo", "Color"])``: the core compares components, and views
    key their types by them (see :meth:`FakeBinaryView.get_type_by_name`).
    """

    def __init__(self, name: Any = None, join: str = "::") -> None:
        if isinstance(name, str):
            self._name = [name]
        elif isinstance(name, QualifiedName):
            self._name = list(name._name)
        elif isinstance(name, (list, tuple)):
            self._name = [str(item) for item in name]
        else:
            self._name = []
        self._join = join

    @property
    def name(self) -> List[str]:
        return self._name

    def __str__(self) -> str:
        return self._join.join(self._name)

    def __repr__(self) -> str:
        return repr(str(self))

    def __eq__(self, other: object) -> bool:
        if isinstance(other, str):
            return str(self) == other
        if isinstance(other, list):
            return self._name == other
        if isinstance(other, QualifiedName):
            return self._name == other._name
        return NotImplemented

    def __hash__(self) -> int:
        return hash(str(self))


def _type_key(name: Any) -> Tuple[str, ...]:
    """The components the core compares when it looks a type name up."""
    return tuple(QualifiedName(name).name)


def _convert_integer(value: int, signed: bool, width: int) -> int:
    """Binary Ninja's ``convert_integer``: ``value`` truncated to ``width`` bytes, read signed or unsigned."""
    if width not in (1, 2, 4, 8):
        raise ValueError(f"the fake converts 1-, 2-, 4- and 8-byte integers only, not {width}-byte ones")
    bits = 8 * width
    value &= (1 << bits) - 1
    if signed and value >> (bits - 1):
        value -= 1 << bits
    return value


class Type:
    """Just enough of ``binaryninja.types.Type``."""

    def __init__(self, type_class: TypeClass, width: int = 0, text: str = "") -> None:
        self._type_class = TypeClass(type_class)
        self._width = width
        self._text = text or self._type_class.name

    @property
    def type_class(self) -> TypeClass:
        return self._type_class

    @property
    def width(self) -> int:
        return self._width

    def immutable_copy(self) -> "Type":
        return self

    def __str__(self) -> str:
        return self._text

    def __repr__(self) -> str:
        return f"<type: {self._text}>"

    @staticmethod
    def int(width: int, sign: Any = True, alternate_name: str = "") -> "IntegerType":
        return IntegerType(width, bool(sign), alternate_name)

    @staticmethod
    def pointer(arch: Any, type: "Type", const: Any = False, volatile: Any = False, ref_type: Any = None, width: Any = None) -> "Type":
        size = width if width is not None else getattr(arch, "address_size", 8)
        return Type(TypeClass.PointerTypeClass, size, f"{type}*")

    @staticmethod
    def float(width: int, alternate_name: str = "") -> "Type":
        return Type(TypeClass.FloatTypeClass, width, alternate_name or {4: "float", 8: "double"}.get(width, "float"))

    @staticmethod
    def enumeration(arch: Any = None, members: Any = None, width: Any = None, sign: Any = False) -> "EnumerationType":
        if width is None:
            if arch is None:
                raise ValueError("the fake needs a width or an architecture to size an enumeration")
            width = arch.address_size
        if width == 0:
            raise ValueError("the fake does not build zero-byte enumerations")
        return EnumerationType(_member_list(members or []), width, bool(sign))

    @staticmethod
    def named_type_from_registered_type(view: Any, name: Any) -> "NamedTypeReferenceType":
        # Like the real API, a name that matches no registered type gives a dangling reference.
        return NamedTypeReferenceType(name, view.get_type_by_name(name))


class IntegerType(Type):
    def __init__(self, width: int, signed: bool = True, alternate_name: str = "") -> None:
        text = alternate_name or f"{'int' if signed else 'uint'}{8 * width}_t"
        super().__init__(TypeClass.IntegerTypeClass, width, text)
        self._signed = signed

    @property
    def signed(self) -> BoolWithConfidence:
        return BoolWithConfidence(self._signed)


def _member_list(members: Any) -> List[Tuple[str, Optional[int]]]:
    parsed: List[Tuple[str, Optional[int]]] = []
    for member in members:
        if isinstance(member, tuple):
            name, value = member
        elif isinstance(member, EnumerationMember):
            name, value = member.name, member.value
        elif isinstance(member, str):
            name, value = member, None
        else:
            raise ValueError(f"the fake cannot use {member!r} as an enumeration member")
        if value is not None and not isinstance(value, int):
            raise TypeError("member values must be int")
        if value is not None and not 0 <= value <= (1 << 64) - 1:
            raise OverflowError("member values are passed to the core as uint64")
        parsed.append((name, value))
    return parsed


class EnumerationType(IntegerType):
    """An enumeration: members are stored the way the core stores them (uint64) and read through ``convert_integer``."""

    def __init__(self, members: List[Tuple[str, Optional[int]]], width: int, signed: bool = False) -> None:
        super().__init__(width, signed)
        self._type_class = TypeClass.EnumerationTypeClass
        self._members = list(members)
        self._registered: Optional[QualifiedName] = None
        self._text = "enum"

    @property
    def members(self) -> List[EnumerationMember]:
        result = []
        following = 0
        for name, value in self._members:
            actual = following if value is None else value
            result.append(EnumerationMember(name, None if value is None else _convert_integer(actual, self._signed, self._width)))
            following = actual + 1
        return result

    @property
    def registered_name(self) -> Optional["NamedTypeReferenceType"]:
        return NamedTypeReferenceType(self._registered, self) if self._registered else None

    def mutable_copy(self) -> "EnumerationBuilder":
        return EnumerationBuilder(list(self._members), self._width, self._signed)

    def _registered_as(self, name: Any) -> "EnumerationType":
        copy = EnumerationType(list(self._members), self._width, self._signed)
        copy._registered = QualifiedName(name)
        copy._text = f"enum {copy._registered}"
        return copy


class EnumerationBuilder:
    def __init__(self, members: List[Tuple[str, Optional[int]]], width: int, signed: bool) -> None:
        self._members = members
        self.width = width
        self.signed = BoolWithConfidence(signed)

    @property
    def type_class(self) -> TypeClass:
        return TypeClass.EnumerationTypeClass

    @property
    def members(self) -> List[EnumerationMember]:
        return self.immutable_copy().members

    def append(self, name: str, value: Optional[int] = None) -> "EnumerationBuilder":
        self._members.extend(_member_list([(name, value)]))
        return self

    def remove(self, i: int) -> "EnumerationBuilder":
        del self._members[i]
        return self

    def replace(self, i: int, name: str, value: int) -> "EnumerationBuilder":
        self._members[i] = _member_list([(name, value)])[0]
        return self

    def immutable_copy(self) -> EnumerationType:
        return EnumerationType(list(self._members), self.width, bool(self.signed))


class NamedTypeReferenceType(Type):
    def __init__(self, name: Any, target: Optional[Type] = None) -> None:
        qualified = QualifiedName(name)
        width = getattr(target, "width", 0) if target is not None else 0
        text = f"enum {qualified}" if isinstance(target, EnumerationType) else str(qualified)
        super().__init__(TypeClass.NamedTypeReferenceClass, width, text)
        self._name = qualified

    @property
    def name(self) -> QualifiedName:
        return self._name

    def target(self, bv: Any) -> Optional[Type]:
        return bv.get_type_by_name(self._name)


# ------------------------------------------------------------------ variables


@dataclass(frozen=True, order=True)
class CoreVariable:
    """A variable without a function (what the UI reports as the token's ``localVar``)."""

    _source_type: int
    index: int
    storage: int

    @property
    def source_type(self) -> VariableSourceType:
        return VariableSourceType(self._source_type)


class Variable:
    """``binaryninja.variable.Variable(func, source_type, index, storage)``; name and type live in the function."""

    def __init__(self, func: Any, source_type: Any, index: int, storage: int) -> None:
        self._function = func
        self._source_type = int(source_type)
        self.index = index
        self.storage = storage

    @classmethod
    def from_core_variable(cls, func: Any, var: Any) -> "Variable":
        return cls(func, var.source_type, var.index, var.storage)

    @property
    def source_type(self) -> VariableSourceType:
        return VariableSourceType(self._source_type)

    @property
    def _identity(self) -> Tuple[int, int, int]:
        return (self._source_type, self.index, self.storage)

    @property
    def name(self) -> str:
        return self._function._var_names.get(self._identity, f"var_{abs(self.storage):x}")

    @property
    def type(self) -> Optional[Type]:
        return self._function._var_types.get(self._identity)

    @property
    def function(self) -> Any:
        return self._function

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Variable):
            return NotImplemented
        return self._function is other._function and self._identity == other._identity

    def __hash__(self) -> int:
        return hash((id(self._function), self._identity))

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return f"<var {self.name}>"


@dataclass(frozen=True)
class SSAVariable:
    var: Variable
    version: int

    @property
    def name(self) -> str:
        return self.var.name


# ------------------------------------------------------------- High Level IL


class FakeHLILInstruction:
    """An HLIL instruction: an operation, named operands and the scalar fields the plugin reads.

    Operands are ``(name, value, type name)`` like the real ``detailed_operands``; they
    are also available as attributes (``instr.condition``).  ``parent`` is the
    instruction this one is an operand of (None for a function's root), set when the
    tree is attached to a function (see ``tests/hlil_builder.py``).
    """

    def __init__(
        self, operation: HighLevelILOperation, operands: List[Tuple[str, Any, str]], size: int = 0, address: int = 0
    ) -> None:
        self._operation = HighLevelILOperation(operation)
        self._operands = list(operands)
        self._size = size
        self._address = address
        self.function: Any = None
        self.parent: Optional[FakeHLILInstruction] = None
        self.expr_index = 0
        self.instr_index = 0
        self.broken = False
        self.fake_expr_type: Optional[Type] = None
        """Test hook: the value ``expr_type`` returns (None: unknown)."""

    @property
    def operation(self) -> HighLevelILOperation:
        if self.broken:
            raise RuntimeError("the core rejected this expression")
        return self._operation

    @property
    def detailed_operands(self) -> List[Tuple[str, Any, str]]:
        return list(self._operands)

    @property
    def size(self) -> int:
        return self._size

    @property
    def address(self) -> int:
        return self._address

    @property
    def expr_type(self) -> Optional[Type]:
        return self.fake_expr_type

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        for operand, value, _ in self.__dict__.get("_operands", ()):
            if operand == name:
                return value
        raise AttributeError(name)

    def __repr__(self) -> str:
        return f"<{self._operation.name} @ {self._address:#x}>"


class FakeHLILFunction:
    """An HLIL function: a root, its statements by instruction index, and the other IL form."""

    def __init__(self, source_function: Any, root: Optional[FakeHLILInstruction], statements: Optional[List[Any]] = None) -> None:
        self.source_function = source_function
        self._root = root
        self._statements = list(statements or [])
        self._ssa: Optional[FakeHLILFunction] = None
        self._non_ssa: Optional[FakeHLILFunction] = None
        self.ssa_error: Optional[BaseException] = None
        self.root_reads = 0
        """Test helper: how often ``root`` was read (reading the whole function starts there)."""

    @property
    def root(self) -> Optional[FakeHLILInstruction]:
        self.root_reads += 1
        return self._root

    @property
    def ssa_form(self) -> Optional["FakeHLILFunction"]:
        if self.ssa_error is not None:
            raise self.ssa_error
        return self._ssa

    @property
    def non_ssa_form(self) -> Optional["FakeHLILFunction"]:
        return self._non_ssa

    def __getitem__(self, index: int) -> Any:
        return self._statements[index]

    def __len__(self) -> int:
        return len(self._statements)

    @property
    def instructions(self) -> Iterator[Any]:
        return iter(self._statements)


# ---------------------------------------------------------------- functions


class FakeSymbol:
    """``binaryninja.types.CoreSymbol``: ``name`` is the raw (possibly mangled) name, ``short_name`` the demangled one."""

    def __init__(self, raw_name: str, short_name: str = "") -> None:
        self._raw = raw_name
        self._short = short_name or raw_name

    @property
    def name(self) -> str:
        return self._raw

    @property
    def raw_name(self) -> str:
        return self._raw

    @property
    def short_name(self) -> str:
        return self._short

    @property
    def full_name(self) -> str:
        return self._short


class FakeArchitecture:
    def __init__(self, name: str, address_size: int = 8, regs: Tuple[str, ...] = ()) -> None:
        self.name = name
        self.address_size = address_size
        self.default_int_size = 4
        self.regs = {reg: object() for reg in regs}


X86_64 = FakeArchitecture(
    "x86_64",
    8,
    ("rax", "rbx", "rcx", "rdx", "rsi", "rdi", "rbp", "rsp", "eax", "ebx", "ecx", "edx", "r8", "r9", "r8d", "r9d"),
)


class FakeFunction:
    """A function with variables, types, user variables and an optional HLIL."""

    def __init__(self, view: "FakeBinaryView", start: int, name: Optional[str] = None, arch: Optional[FakeArchitecture] = None) -> None:
        self.view = view
        self.start = start
        # ``name`` is the symbol's raw name, as the real ``Function.name`` returns it (mangled in
        # C++ binaries); ``short_name`` is a test hook for the demangled name (None: same as ``name``).
        self.name = name or f"sub_{start:x}"
        self.short_name: Optional[str] = None
        self.arch = arch if arch is not None else X86_64
        self._var_names: Dict[Tuple[int, int, int], str] = {}
        self._var_types: Dict[Tuple[int, int, int], Optional[Type]] = {}
        self._locals: List[Variable] = []
        self._params: List[Variable] = []
        self._user_vars: Dict[Tuple[int, int, int], Tuple[Type, str]] = {}
        self._hlil: Optional[FakeHLILFunction] = None
        self.hlil_ready = True
        self.hlil_requests = 0
        self.create_user_var_error: Optional[BaseException] = None

    def add_variable(
        self,
        name: str,
        var_type: Optional[Type] = None,
        *,
        source_type: VariableSourceType = VariableSourceType.RegisterVariableSourceType,
        index: int = 0,
        storage: Optional[int] = None,
        parameter: bool = False,
    ) -> Variable:
        """Test hook: a variable of this function (the real function finds them itself)."""
        storage = storage if storage is not None else 100 + len(self._locals) + len(self._params)
        var = Variable(self, source_type, index, storage)
        self._var_names[var._identity] = name
        self._var_types[var._identity] = var_type
        (self._params if parameter else self._locals).append(var)
        return var

    def set_hlil(self, hlil: Optional[FakeHLILFunction], *, ready: bool = True) -> None:
        """Test hook: the function's HLIL, and whether it has been generated already."""
        self._hlil = hlil
        self.hlil_ready = ready

    @property
    def symbol(self) -> FakeSymbol:
        return FakeSymbol(self.name, self.short_name or "")

    @property
    def vars(self) -> List[Variable]:
        return list(self._locals) + list(self._params)

    @property
    def parameter_vars(self) -> List[Variable]:
        return list(self._params)

    @property
    def hlil(self) -> Optional[FakeHLILFunction]:
        self.hlil_requests += 1
        self.hlil_ready = True
        return self._hlil

    @property
    def high_level_il(self) -> Optional[FakeHLILFunction]:
        return self.hlil

    @property
    def hlil_if_available(self) -> Optional[FakeHLILFunction]:
        return self._hlil if self.hlil_ready else None

    def create_user_var(self, var: Variable, var_type: Any, name: str, ignore_disjoint_uses: bool = False) -> None:
        if isinstance(var_type, str):
            raise TypeError("the fake does not parse type strings")
        if self.create_user_var_error is not None:
            raise self.create_user_var_error
        identity = var._identity
        before = (self._var_types.get(identity), self._var_names.get(identity), self._user_vars.get(identity))

        def do() -> None:
            self._var_types[identity] = var_type.immutable_copy()
            self._var_names[identity] = name
            self._user_vars[identity] = (var_type, name)

        def undo() -> None:
            self._var_types[identity], self._var_names[identity] = before[0], before[1]
            if before[2] is None:
                self._user_vars.pop(identity, None)
            else:
                self._user_vars[identity] = before[2]

        self.view._apply(do, undo)

    def is_var_user_defined(self, var: Variable) -> bool:
        return var._identity in self._user_vars

    def get_variable_by_name(self, name: str) -> Optional[Variable]:
        for var in self.vars:
            if var.name == name:
                return var
        return None

    def __repr__(self) -> str:
        return f"<func: {self.name}@{self.start:#x}>"


# -------------------------------------------------------------- binary views


class FakeFileMetadata:
    def __init__(self, filename: str = "") -> None:
        self.filename = filename


class FakeTypeMapping:
    """``binaryninja.binaryview.TypeMapping``, what ``BinaryView.types`` returns (a fresh one per access).

    As in the real class, iterating a fresh mapping yields ``(QualifiedName, Type)``
    pairs one at a time, building each Python ``Type`` object only when it is reached,
    while ``items()``, ``keys()`` and ``len()`` build the objects of every type first.
    The view counts the ``Type`` objects built in ``type_objects_built``.
    """

    def __init__(self, view: "FakeBinaryView") -> None:
        self._view = view
        self._cache: Optional[Dict[QualifiedName, Type]] = None

    def _pairs(self) -> Iterator[Tuple[QualifiedName, Type]]:
        for key, type_obj in list(self._view._types.items()):
            self._view.type_objects_built += 1
            yield QualifiedName(list(key)), type_obj

    def __iter__(self) -> Iterator[Any]:
        if self._cache is not None:
            yield from self._cache  # names, once the cache is built
            return
        cache: Dict[QualifiedName, Type] = {}
        for name, type_obj in self._pairs():
            cache[name] = type_obj
            yield name, type_obj
        self._cache = cache

    def _build_type_cache(self) -> Dict[QualifiedName, Type]:
        if self._cache is None:
            self._cache = dict(self._pairs())
        return self._cache

    def items(self) -> Any:
        return self._build_type_cache().items()

    def keys(self) -> Any:
        return self._build_type_cache().keys()

    def __len__(self) -> int:
        return len(self._build_type_cache())

    def __getitem__(self, key: Any) -> Type:
        if self._cache is None:
            found = self._view.get_type_by_name(key)
            if found is None:
                raise KeyError(key)
            return found
        return self._cache[key]

    def __contains__(self, key: Any) -> bool:
        try:
            self[key]
        except KeyError:
            return False
        return True


class FakeBinaryView:
    """A view with types, functions and Binary Ninja-like undo actions."""

    def __init__(self, filename: str = "sample.bin") -> None:
        self.file = FakeFileMetadata(filename)
        self._types: Dict[Tuple[str, ...], Type] = {}
        """Types by the components of their qualified names, as the core keys them."""
        self._functions: Dict[int, FakeFunction] = {}
        self._symbols: Dict[int, FakeSymbol] = {}
        self.session_data: Dict[str, Any] = {}
        self.analysis_updates = 0
        self.define_error: Optional[BaseException] = None
        self.types_error: Optional[BaseException] = None
        self.type_objects_built = 0
        """Test helper: how many ``Type`` objects the mappings returned by ``types`` have built."""
        self._journal: Optional[List[Tuple[Callable[[], None], Callable[[], None]]]] = None
        self._journal_id = 0
        self._undo: List[List[Tuple[Callable[[], None], Callable[[], None]]]] = []
        self._redo: List[List[Tuple[Callable[[], None], Callable[[], None]]]] = []

    # -- functions --------------------------------------------------------------

    def add_function(
        self, addr: int, plat: Any = None, auto_discovered: bool = False, func_type: Any = None, *, name: Optional[str] = None
    ) -> FakeFunction:
        """Create a function (the real method returns the function too; ``name`` is a test hook)."""
        function = FakeFunction(self, addr, name)
        self._functions[addr] = function
        return function

    @property
    def functions(self) -> List[FakeFunction]:
        return [self._functions[addr] for addr in sorted(self._functions)]

    def get_function_at(self, addr: int, plat: Any = None) -> Optional[FakeFunction]:
        return self._functions.get(addr)

    def add_symbol(self, addr: int, raw_name: str, short_name: str = "") -> FakeSymbol:
        """Test hook: a symbol at ``addr`` (the real view creates symbols from analysis and loaders)."""
        symbol = FakeSymbol(raw_name, short_name or raw_name)
        self._symbols[addr] = symbol
        return symbol

    def get_symbol_at(self, addr: int, namespace: Any = None, ordered_filter: Any = None) -> Optional[FakeSymbol]:
        return self._symbols.get(addr)

    # -- types --------------------------------------------------------------------

    @property
    def types(self) -> FakeTypeMapping:
        """A fresh :class:`FakeTypeMapping` of the view's types, like the real ``TypeMapping``."""
        if self.types_error is not None:
            raise self.types_error
        return FakeTypeMapping(self)

    @property
    def type_names(self) -> List[QualifiedName]:
        return [QualifiedName(list(key)) for key in sorted(self._types)]

    def define_user_type(self, name: Any, type_obj: Any) -> None:
        if self.define_error is not None:
            raise self.define_error
        if name is None:
            raise ValueError("the fake needs a type name (it never parses one out of a type string)")
        if isinstance(type_obj, str):
            raise TypeError("the fake does not parse type strings")
        key = _type_key(name)
        stored = type_obj.immutable_copy()
        if isinstance(stored, EnumerationType):
            stored = stored._registered_as(QualifiedName(list(key)))
        old = self._types.get(key)
        self._apply(lambda: self._types.__setitem__(key, stored), lambda: self._restore_type(key, old))

    def undefine_user_type(self, name: Any) -> None:
        key = _type_key(name)
        old = self._types.get(key)
        self._apply(lambda: self._types.pop(key, None), lambda: self._restore_type(key, old))

    def _restore_type(self, key: Tuple[str, ...], type_obj: Optional[Type]) -> None:
        if type_obj is None:
            self._types.pop(key, None)
        else:
            self._types[key] = type_obj

    def get_type_by_name(self, name: Any) -> Optional[Type]:
        """Looked up by components: ``"Foo::Color"`` (one component) does not find ``["Foo", "Color"]``."""
        return self._types.get(_type_key(name))

    def show_markdown_report(self, title: str, contents: str, plaintext: str = "") -> None:
        markdown_reports.append((title, contents, plaintext))

    def update_analysis(self) -> None:
        self.analysis_updates += 1

    def update_analysis_and_wait(self) -> None:
        self.analysis_updates += 1

    # -- undo -----------------------------------------------------------------------

    def _apply(self, do: Callable[[], None], undo: Callable[[], None]) -> None:
        do()
        if self._journal is not None:
            self._journal.append((do, undo))
        else:
            self._undo.append([(do, undo)])
            self._redo.clear()

    def begin_undo_actions(self, anonymous_allowed: bool = True) -> str:
        if self._journal is not None:
            raise RuntimeError("the fake does not model nested undo actions")
        self._journal = []
        self._journal_id += 1
        return f"undo-{self._journal_id}"

    def commit_undo_actions(self, id: Optional[str] = None) -> None:
        if self._journal is None:
            raise RuntimeError("no undo actions in progress")
        if self._journal:
            self._undo.append(self._journal)
            self._redo.clear()
        self._journal = None

    def revert_undo_actions(self, id: Optional[str] = None) -> None:
        if self._journal is None:
            raise RuntimeError("no undo actions in progress")
        for _, undo in reversed(self._journal):
            undo()
        self._journal = None

    @contextlib.contextmanager
    def undoable_transaction(self) -> Iterator[str]:
        state = self.begin_undo_actions(False)
        try:
            yield state
        except BaseException:
            self.revert_undo_actions(state)
            raise
        self.commit_undo_actions(state)

    def undo(self) -> None:
        if self._undo:
            group = self._undo.pop()
            for _, undo in reversed(group):
                undo()
            self._redo.append(group)

    def redo(self) -> None:
        if self._redo:
            group = self._redo.pop()
            for do, _ in group:
                do()
            self._undo.append(group)

    @property
    def undo_depth(self) -> int:
        """Test helper: the number of undo steps recorded."""
        return len(self._undo)


BinaryView = FakeBinaryView
TypeMapping = FakeTypeMapping
Function = FakeFunction
CoreSymbol = FakeSymbol
HighLevelILInstruction = FakeHLILInstruction
HighLevelILFunction = FakeHLILFunction
Architecture = FakeArchitecture


def reset() -> None:
    """Forget every registration, setting, answer, form, message box and log message."""
    PluginCommand._clear()
    Settings._clear()
    BackgroundTaskThread.started.clear()
    _answers.clear()
    interaction_calls.clear()
    message_boxes.clear()
    forms.clear()
    log_messages.clear()
    main_thread_calls.clear()
    markdown_reports.clear()
    _state.update(ui=True, main_thread_error=None)
