"""Compare the fake API, and the plugin's use of it, with the real Binary Ninja API.

The real ``binaryninja`` package is never imported (it needs the licensed native
core); its Python sources are parsed with ``ast``.  The module is skipped when
no installation is found.  Set ``BN_API_PATH`` to the directory that contains
the ``binaryninja`` package to check a specific installation.
"""

from __future__ import annotations

import ast
import inspect
import os
from typing import Dict, List, Optional, Set

import binaryninja as fake
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _candidates():
    configured = os.environ.get("BN_API_PATH")
    if configured:
        yield configured
    local = os.environ.get("LOCALAPPDATA")
    if local:
        yield os.path.join(local, "Programs", "Vector35", "BinaryNinja", "python")
    yield os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Vector35", "BinaryNinja", "python")
    yield "/Applications/Binary Ninja.app/Contents/Resources/python"
    yield os.path.expanduser("~/binaryninja/python")
    yield "/opt/binaryninja/python"


def _find_api() -> Optional[str]:
    for base in _candidates():
        package = os.path.join(base, "binaryninja")
        if os.path.isfile(os.path.join(package, "highlevelil.py")) and os.path.isfile(os.path.join(package, "enums.py")):
            return package
    return None


API = _find_api()
pytestmark = pytest.mark.skipif(API is None, reason="the Binary Ninja Python API sources were not found")

_TREES: Dict[str, ast.Module] = {}


def _module(name: str) -> ast.Module:
    if name not in _TREES:
        assert API is not None
        with open(os.path.join(API, name + ".py"), encoding="utf-8") as handle:
            _TREES[name] = ast.parse(handle.read())
    return _TREES[name]


def _definition(module: str, qualname: str) -> ast.AST:
    scope: List[ast.stmt] = _module(module).body
    node: Optional[ast.AST] = None
    for part in qualname.split("."):
        matches = [n for n in scope if isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name == part]
        assert matches, f"{module}.{qualname} does not exist in the real API"
        node = matches[0]
        scope = node.body  # type: ignore[attr-defined]
    assert node is not None
    return node


def _real_parameters(module: str, qualname: str) -> List[str]:
    func = _definition(module, qualname)
    assert isinstance(func, ast.FunctionDef)
    args = func.args
    names = [arg.arg for arg in args.posonlyargs + args.args]
    if names and names[0] in ("self", "cls"):
        names = names[1:]
    return [name for name in names + [arg.arg for arg in args.kwonlyargs] if name != "handle"]


def _is_property(node: ast.AST) -> bool:
    return isinstance(node, ast.FunctionDef) and any(
        isinstance(decorator, ast.Name) and decorator.id == "property" for decorator in node.decorator_list
    )


FUNCTIONS = [
    ("plugin", "PluginCommand.register", fake.PluginCommand.register),
    ("plugin", "PluginCommand.register_for_function", fake.PluginCommand.register_for_function),
    ("settings", "Settings.__init__", fake.Settings.__init__),
    ("settings", "Settings.register_group", fake.Settings.register_group),
    ("settings", "Settings.register_setting", fake.Settings.register_setting),
    ("settings", "Settings.contains", fake.Settings.contains),
    ("settings", "Settings.get_string", fake.Settings.get_string),
    ("interaction", "get_choice_input", fake.get_choice_input),
    ("interaction", "show_message_box", fake.show_message_box),
    ("log", "log_info", fake.log_info),
    ("log", "log_warn", fake.log_warn),
    ("log", "log_error", fake.log_error),
    ("__init__", "core_ui_enabled", fake.core_ui_enabled),
    ("binaryview", "BinaryView.get_function_at", fake.FakeBinaryView.get_function_at),
    ("binaryview", "BinaryView.get_symbol_at", fake.FakeBinaryView.get_symbol_at),
    ("binaryview", "BinaryView.show_markdown_report", fake.FakeBinaryView.show_markdown_report),
]


@pytest.mark.parametrize("module, qualname, fake_object", FUNCTIONS, ids=[f"{m}.{q}" for m, q, _ in FUNCTIONS])
def test_fake_signatures_match_the_real_api(module, qualname, fake_object):
    real = _real_parameters(module, qualname)
    parameters = list(inspect.signature(fake_object).parameters.values())
    if parameters and parameters[0].name in ("self", "cls"):
        parameters = parameters[1:]
    parameters = [p for p in parameters if p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD) and p.name != "handle"]
    names = [p.name for p in parameters]
    assert names[: len(real)] == real, f"fake {qualname}{names} differs from the real {real}"
    extra = parameters[len(real):]
    assert all(p.default is not p.empty for p in extra), f"fake-only parameters of {qualname} need defaults"


PROPERTIES = [
    ("binaryview", "BinaryView", ["functions", "file"]),
    ("function", "Function", ["name", "symbol", "start", "parameter_vars", "hlil"]),
    ("highlevelil", "HighLevelILFunction", ["root", "ssa_form", "instructions"]),
    ("highlevelil", "HighLevelILInstruction", ["operation", "size", "address", "detailed_operands", "expr_type"]),
    ("variable", "Variable", ["name", "type"]),
    ("types", "CoreSymbol", ["name", "short_name"]),
]


@pytest.mark.parametrize("module, cls, names", PROPERTIES, ids=[f"{m}.{c}" for m, c, _ in PROPERTIES])
def test_used_properties_exist_in_the_real_api(module, cls, names):
    body = _definition(module, cls).body  # type: ignore[attr-defined]
    properties = {node.name for node in body if _is_property(node)}
    assert not sorted(set(names) - properties), f"{cls} lacks {sorted(set(names) - properties)}"


def _class_attributes(module: str, cls: str) -> List[str]:
    body = _definition(module, cls).body  # type: ignore[attr-defined]
    names = []
    for node in body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.append(node.target.id)
        elif isinstance(node, ast.Assign):
            names.extend(target.id for target in node.targets if isinstance(target, ast.Name))
    return names


def test_variable_identity_fields_exist():
    assert {"index", "storage"} <= set(_class_attributes("variable", "CoreVariable"))
    assert _real_parameters("variable", "Variable.__init__") == ["func", "source_type", "index", "storage"]


def test_ssa_variable_fields():
    real = [name for name in _class_attributes("mediumlevelil", "SSAVariable") if not name.startswith("__")]
    assert list(fake.SSAVariable.__dataclass_fields__) == real


ENUMS = [
    "HighLevelILOperation",
    "TypeClass",
    "VariableSourceType",
    "MessageBoxButtonSet",
    "MessageBoxIcon",
    "MessageBoxButtonResult",
    "SettingsScope",
    "PluginCommandType",
]


@pytest.mark.parametrize("name", ENUMS)
def test_enum_values_match_the_real_api(name):
    node = _definition("enums", name)
    real = {
        target.id: ast.literal_eval(statement.value)
        for statement in node.body  # type: ignore[attr-defined]
        if isinstance(statement, ast.Assign)
        for target in statement.targets
        if isinstance(target, ast.Name)
    }
    enum_class = getattr(fake, name)
    assert {key: member.value for key, member in enum_class.__members__.items()} == real


def _operation_classes() -> Dict[str, str]:
    for node in _module("highlevelil").body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "ILInstruction" for t in node.targets):
            assert isinstance(node.value, ast.Dict)
            return {key.attr: value.id for key, value in zip(node.value.keys, node.value.values)}  # type: ignore[union-attr]
    raise AssertionError("highlevelil.ILInstruction was not found")


def _roles(cls: str) -> List[str]:
    seen: Set[str] = set()
    pending = [cls]
    while pending:
        name = pending.pop(0)
        if name in seen:
            continue
        seen.add(name)
        node = _definition("highlevelil", name)
        assert isinstance(node, ast.ClassDef)
        for item in node.body:
            if _is_property(item) and item.name == "detailed_operands":  # type: ignore[union-attr]
                tuples = [n for n in ast.walk(item) if isinstance(n, ast.Tuple) and n.elts and isinstance(n.elts[0], ast.Constant)]
                return [t.elts[0].value for t in tuples]  # type: ignore[union-attr]
        pending.extend(base.id for base in node.bases if isinstance(base, ast.Name) and base.id.startswith("HighLevelIL"))
    return []


#: The operand names the adapter reads, per operation (a subset of the real operands).
ROLES_READ = {
    "HLIL_DEREF_FIELD": {"src", "offset"},
    "HLIL_STRUCT_FIELD": {"src", "offset"},
    "HLIL_ARRAY_INDEX": {"src", "index"},
    "HLIL_ASSIGN": {"dest", "src"},
    "HLIL_VAR": {"var"},
    "HLIL_VAR_SSA": {"var"},
    "HLIL_CALL": {"dest", "params"},
    "HLIL_CONST_PTR": {"constant"},
}


@pytest.mark.parametrize("operation, roles", sorted(ROLES_READ.items()))
def test_operand_roles_the_adapter_reads_exist(operation, roles):
    assert roles <= set(_roles(_operation_classes()[operation])), operation


def _top_level_names() -> Set[str]:
    names: Set[str] = set()
    star_modules = []
    for node in _module("__init__").body:
        if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
            if node.names[0].name == "*":
                star_modules.append(node.module)
            else:
                names.update(alias.asname or alias.name for alias in node.names)
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
    for module in star_modules:
        if not os.path.isfile(os.path.join(API, module + ".py")):  # type: ignore[arg-type]
            continue
        for node in _module(module).body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.Assign):
                names.update(target.id for target in node.targets if isinstance(target, ast.Name))
    return {name for name in names if not name.startswith("_")}


def _plugin_trees() -> List[ast.Module]:
    trees = []
    for name in ("plugin.py", "bn_adapter.py"):
        with open(os.path.join(ROOT, "com_mta_race", name), encoding="utf-8") as handle:
            trees.append(ast.parse(handle.read()))
    return trees


def test_every_bn_name_used_by_the_plugin_exists():
    available = _top_level_names()
    used = {
        node.attr
        for tree in _plugin_trees()
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "bn"
    }
    assert used, "the plugin does not use the API at all?"
    assert not sorted(used - available), f"missing in the real API: {sorted(used - available)}"
    for name in used:
        assert hasattr(fake, name), f"the fake lacks {name}"


MIN_COPIED_TEXT = 24


def _texts(path: str) -> List[str]:
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    texts = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = " ".join(node.value.split())
            if len(text) >= MIN_COPIED_TEXT and " " in text:
                texts.append(text)
    return texts


def test_no_text_is_copied_from_the_real_api():
    assert API is not None
    corpus = []
    for folder, _, names in os.walk(API):
        for name in sorted(names):
            if name.endswith(".py"):
                with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as handle:
                    corpus.append(" ".join(handle.read().split()))
    real = "\n".join(corpus)
    ours = [os.path.join(ROOT, "tests", "fake_binaryninja", "binaryninja", "__init__.py")]
    for folder, _, names in os.walk(os.path.join(ROOT, "com_mta_race")):
        ours.extend(os.path.join(folder, name) for name in sorted(names) if name.endswith(".py"))
    copied = [(os.path.relpath(path, ROOT), text) for path in ours for text in _texts(path) if text in real]
    assert not copied, f"text found verbatim in the Binary Ninja API sources: {copied}"
