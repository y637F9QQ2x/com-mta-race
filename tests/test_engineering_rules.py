"""Static checks of the repository's engineering rules (no plugin code is executed)."""

from __future__ import annotations

import ast
import io
import os
import sys
import tokenize
import unicodedata

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = os.path.join(ROOT, "com_mta_race")
SKIPPED = ("__pycache__", ".pytest_cache", ".git", ".venv", "venv", "htmlcov", "node_modules", ".mypy_cache")
CORE_MODULES = ("errors", "model", "normalize", "apartment", "locks", "rmw", "pairs", "report")


def _python_files(base: str) -> list:
    found = []
    for directory, subdirectories, files in os.walk(base):
        subdirectories[:] = sorted(name for name in subdirectories if name not in SKIPPED)
        found.extend(os.path.join(directory, name) for name in sorted(files) if name.endswith(".py"))
    return found


PACKAGE_FILES = [os.path.join(ROOT, "__init__.py")] + _python_files(PACKAGE)
CORE_FILES = _python_files(os.path.join(PACKAGE, "core"))
TEST_FILES = _python_files(os.path.join(ROOT, "tests"))
BN_FILES = {os.path.join(PACKAGE, name) for name in ("bn_adapter.py", "plugin.py")}


def _rel(path: str) -> str:
    return os.path.relpath(path, ROOT).replace(os.sep, "/")


def _tree(path: str) -> ast.Module:
    with open(path, encoding="utf-8") as handle:
        return ast.parse(handle.read(), filename=path)


def _imports(tree: ast.AST) -> list:
    result = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.extend((0, alias.name, []) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            result.append((node.level, node.module or "", [alias.name for alias in node.names]))
    return result


def _read(name: str) -> str:
    with open(os.path.join(ROOT, name), encoding="utf-8") as handle:
        return handle.read()


def test_the_required_layout_exists():
    names = {_rel(path) for path in PACKAGE_FILES}
    assert {
        "__init__.py",
        "com_mta_race/__init__.py",
        "com_mta_race/bn_adapter.py",
        "com_mta_race/plugin.py",
        "com_mta_race/core/__init__.py",
    } | {f"com_mta_race/core/{module}.py" for module in CORE_MODULES} <= names
    tests = {_rel(path) for path in TEST_FILES}
    assert {
        "tests/conftest.py",
        "tests/fake_binaryninja/binaryninja/__init__.py",
        "tests/test_adapter.py",
        "tests/test_plugin.py",
        "tests/test_manifest.py",
        "tests/test_registration.py",
        "tests/test_api_conformance.py",
        "tests/test_core_fuzz.py",
    } <= tests
    for module in CORE_MODULES:
        assert f"tests/test_core_{module}.py" in tests, module


@pytest.mark.parametrize("path", CORE_FILES, ids=_rel)
def test_core_imports_only_the_standard_library(path):
    for level, module, _ in _imports(_tree(path)):
        if level:
            continue
        top = module.split(".")[0]
        assert top != "binaryninja", f"{_rel(path)} imports binaryninja"
        assert top in sys.stdlib_module_names, f"{_rel(path)} imports the non-stdlib module {module}"


@pytest.mark.parametrize("path", CORE_FILES, ids=_rel)
def test_core_never_mentions_binaryninja(path):
    with open(path, encoding="utf-8") as handle:
        source = handle.read()
    assert "import binaryninja" not in source and "from binaryninja" not in source


@pytest.mark.parametrize("path", PACKAGE_FILES, ids=_rel)
def test_package_imports_are_relative(path):
    for level, module, _ in _imports(_tree(path)):
        if level:
            continue
        top = module.split(".")[0]
        assert top != "com_mta_race", f"{_rel(path)} imports its own package absolutely"
        if top == "binaryninja":
            assert path in BN_FILES, f"{_rel(path)} must not import binaryninja"
        else:
            assert top != "binaryninjaui", f"{_rel(path)} must not import binaryninjaui"
            assert top in sys.stdlib_module_names, f"{_rel(path)} imports {module}"


def test_entry_point_has_the_required_shape():
    tree = _tree(os.path.join(ROOT, "__init__.py"))
    (handler,) = [node for node in tree.body if isinstance(node, ast.Try)]
    first = handler.body[0]
    assert isinstance(first, ast.ImportFrom) and first.level == 1 and first.module == "com_mta_race.plugin"
    assert [(alias.name, alias.asname) for alias in first.names] == [("register", "_r")]
    call = handler.body[1]
    assert isinstance(call, ast.Expr) and isinstance(call.value, ast.Call) and call.value.func.id == "_r"
    (except_handler,) = handler.handlers
    assert isinstance(except_handler.type, ast.Name) and except_handler.type.id == "ImportError"


DANGEROUS_CALLS = {"eval", "exec", "compile", "__import__", "breakpoint", "input"}
DANGEROUS_MODULES = {
    "subprocess", "socket", "ssl", "urllib", "http", "ftplib", "smtplib", "telnetlib", "xmlrpc", "requests",
    "pickle", "marshal", "shelve", "ctypes", "multiprocessing", "webbrowser", "asyncio",
}
DANGEROUS_OS = {"system", "popen", "startfile", "fork", "forkpty", "remove", "unlink"}


def _dangerous_os(name: str) -> bool:
    return name in DANGEROUS_OS or name.startswith(("spawn", "exec", "posix_spawn"))


def _forbidden_os_uses(tree: ast.AST) -> list:
    aliases = {"os"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            aliases.update(alias.asname for alias in node.names if alias.name == "os" and alias.asname)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and not node.level and node.module == "os":
            found.extend(
                f"line {node.lineno}: from os import {alias.name}"
                for alias in node.names
                if alias.name == "*" or _dangerous_os(alias.name)
            )
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in aliases:
                if _dangerous_os(func.attr):
                    found.append(f"line {node.lineno}: {func.value.id}.{func.attr}()")
    return found


@pytest.mark.parametrize("path", PACKAGE_FILES, ids=_rel)
def test_no_dynamic_code_processes_network_or_telemetry(path):
    tree = _tree(path)
    for level, module, _ in _imports(tree):
        assert level or module.split(".")[0] not in DANGEROUS_MODULES, f"{_rel(path)} imports {module}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                assert func.id not in DANGEROUS_CALLS, f"{_rel(path)}:{node.lineno} calls {func.id}"
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "importlib":
                assert func.attr != "import_module", f"{_rel(path)}:{node.lineno}"
    assert not _forbidden_os_uses(tree), f"{_rel(path)}: {_forbidden_os_uses(tree)}"


def test_the_os_check_catches_every_form():
    for source in (
        "from os import execvp",
        "from os import *",
        "import os as o\no.system('x')",
        "import os\nos.posix_spawnp('x', ['x'], {})",
        "import os\nos.unlink('x')",
    ):
        assert _forbidden_os_uses(ast.parse(source)), source
    assert _forbidden_os_uses(ast.parse("import os\nos.path.join('a', 'b')\nfrom os import path")) == []


@pytest.mark.parametrize("path", CORE_FILES, ids=_rel)
def test_core_does_no_file_io(path):
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "open", f"{_rel(path)}:{node.lineno} opens a file"
        if isinstance(node, ast.Attribute):
            assert node.attr not in ("write_text", "write_bytes", "read_text", "read_bytes", "mkdir"), _rel(path)


@pytest.mark.parametrize("path", CORE_FILES, ids=_rel)
def test_core_has_no_module_level_mutable_state(path):
    tree = _tree(path)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        names = [t.id for t in targets if isinstance(t, ast.Name)]
        if names == ["__all__"]:
            continue
        assert not isinstance(value, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)), (
            f"{_rel(path)}:{node.lineno} binds a mutable container at module level")
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
            assert value.func.id not in {"list", "dict", "set", "bytearray", "defaultdict"}, f"{_rel(path)}:{node.lineno}"
    for node in ast.walk(tree):
        assert not isinstance(node, (ast.Global, ast.Nonlocal)), f"{_rel(path)}:{node.lineno} uses global state"


@pytest.mark.parametrize("path", CORE_FILES, ids=_rel)
def test_core_raises_only_its_own_errors_or_argument_errors(path):
    allowed = {"ParseError", "ComMtaRaceError", "TypeError", "ValueError"}
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Raise) and node.exc is not None:
            target = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
            name = target.id if isinstance(target, ast.Name) else getattr(target, "attr", "")
            assert name in allowed, f"{_rel(path)}:{node.lineno} raises {name}"


@pytest.mark.parametrize("path", PACKAGE_FILES + TEST_FILES, ids=_rel)
def test_sources_parse_with_the_python_310_grammar(path):
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read(), filename=path, feature_version=(3, 10))
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Match)], "keep to if/elif"


NEWER_NAMES = {
    ("typing", "Self"), ("typing", "override"), ("typing", "Never"), ("typing", "LiteralString"),
    ("typing", "assert_never"), ("typing", "reveal_type"), ("typing", "TypeVarTuple"), ("typing", "Unpack"),
    ("typing", "TypeAliasType"), ("datetime", "UTC"), ("itertools", "batched"), ("enum", "StrEnum"),
    ("contextlib", "chdir"), ("hashlib", "file_digest"), ("asyncio", "TaskGroup"),
}


@pytest.mark.parametrize("path", PACKAGE_FILES + TEST_FILES, ids=_rel)
def test_no_apis_newer_than_python_310(path):
    tree = _tree(path)
    for _, module, names in _imports(tree):
        assert module.split(".")[0] != "tomllib", f"{_rel(path)} imports tomllib"
        for name in names:
            assert (module, name) not in NEWER_NAMES, f"{_rel(path)} imports {module}.{name}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            assert (node.value.id, node.attr) not in NEWER_NAMES, f"{_rel(path)}:{node.lineno}"
        if isinstance(node, ast.Name):
            assert node.id not in {"ExceptionGroup", "BaseExceptionGroup"}, f"{_rel(path)}:{node.lineno}"
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            assert not getattr(node, "type_params", None), f"{_rel(path)}:{node.lineno} uses PEP 695 generics"
        assert type(node).__name__ not in {"TypeAlias", "TryStar"}, f"{_rel(path)}:{node.lineno}"


@pytest.mark.parametrize("path", PACKAGE_FILES + TEST_FILES, ids=_rel)
def test_modules_with_code_postpone_annotations(path):
    tree = _tree(path)
    if not any(isinstance(node, (ast.FunctionDef, ast.ClassDef)) for node in tree.body):
        return
    assert any(
        isinstance(node, ast.ImportFrom) and node.module == "__future__" and any(a.name == "annotations" for a in node.names)
        for node in tree.body
    ), f"{_rel(path)} lacks 'from __future__ import annotations'"


@pytest.mark.skipif(not hasattr(tokenize, "FSTRING_START"),
                    reason="Python < 3.12 already refuses to compile PEP 701 f-strings")
@pytest.mark.parametrize("path", PACKAGE_FILES + TEST_FILES, ids=_rel)
def test_fstrings_are_python_310_compatible(path):
    quotes = []
    with open(path, encoding="utf-8") as handle:
        source = handle.read()
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.FSTRING_START:
            quote = token.string.lstrip("rRbBuUfF")[:1]
            assert not (quotes and quotes[-1] == quote), (_rel(path), token.start)
            quotes.append(quote)
        elif token.type == tokenize.FSTRING_END and quotes:
            quotes.pop()
        elif quotes and token.type == tokenize.STRING:
            assert token.string.lstrip("rRbBuUfF")[:1] != quotes[-1], (_rel(path), token.start)
            assert "\\" not in token.string, (_rel(path), token.start)


@pytest.mark.parametrize("path", PACKAGE_FILES + TEST_FILES, ids=_rel)
def test_no_invisible_or_bidi_characters(path):
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    assert not [(i, hex(ord(c))) for i, c in enumerate(text) if unicodedata.category(c) == "Cf"]


def _shipped_text_files() -> list:
    found = []
    for directory, subdirectories, files in os.walk(ROOT):
        subdirectories[:] = [name for name in subdirectories if name not in SKIPPED]
        for name in files:
            if name.endswith((".py", ".md", ".json", ".toml", ".yml")) or name in ("LICENSE", ".gitignore", ".gitattributes"):
                found.append(os.path.join(directory, name))
    return found


def test_text_files_are_utf8_lf_without_bom():
    for path in _shipped_text_files():
        with open(path, "rb") as handle:
            raw = handle.read()
        assert not raw.startswith(b"\xef\xbb\xbf"), _rel(path)
        assert b"\r" not in raw, f"{_rel(path)} has CR line endings"
        raw.decode("utf-8")


def test_no_em_or_en_dashes_in_shipped_text():
    for path in _shipped_text_files():
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        assert "\u2014" not in text, f"{_rel(path)} has an em-dash"
        assert "\u2013" not in text, f"{_rel(path)} has an en-dash"


#: Signs of a machine's paths, spelled in pieces so this file does not match itself.
MACHINE_PATHS = tuple(a + b for a, b in ((b"/ho", b"me/"), (b"/Us", b"ers/"), (b":\\Us", b"ers"),
                                         (b":/Us", b"ers"), (b"AppD", b"ata"), (b":/To", b"ols"), (b":\\To", b"ols")))


def test_shipped_files_name_no_machine_paths():
    for path in _shipped_text_files():
        with open(path, "rb") as handle:
            raw = handle.read()
        for needle in MACHINE_PATHS:
            assert needle not in raw, (_rel(path), needle)


PERF_VARIABLE = "COM_MTA_RACE_PERF"
CLOCKS = {"perf_counter", "monotonic", "process_time", "thread_time", "time",
          "perf_counter_ns", "monotonic_ns", "process_time_ns", "time_ns"}


def _wall_clock_budget_asserts(tree: ast.AST) -> list:
    """Line numbers of asserts that compare a wall-clock reading in ``tree``.

    A clock read is caught whether it sits directly in the assert's comparison
    or is carried there through intermediate variables (``start =
    time.perf_counter()`` ... ``elapsed = time.perf_counter() - start`` ...
    ``assert elapsed < BUDGET``), so splitting a timing budget across statements
    does not slip past the guard.
    """
    imported = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "time"
        for alias in node.names
        if alias.name in CLOCKS
    }

    def reads_clock(expr: ast.AST) -> bool:
        for node in ast.walk(expr):
            if isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "time":
                    if func.attr in CLOCKS:
                        return True
                if isinstance(func, ast.Name) and func.id in imported:
                    return True
        return False

    def targets_and_value(node: ast.AST):
        if isinstance(node, ast.Assign):
            return node.targets, node.value
        if isinstance(node, (ast.AnnAssign, ast.AugAssign)) and node.value is not None:
            return [node.target], node.value
        return None, None

    # Names that carry a clock reading, computed to a fixpoint so a budget built
    # up over several assignments (elapsed = end - start) taints the comparison.
    tainted: set = set()
    changed = True
    while changed:
        changed = False
        for node in ast.walk(tree):
            targets, value = targets_and_value(node)
            if value is None:
                continue
            names = [t.id for t in targets if isinstance(t, ast.Name)]
            if not names:
                continue
            uses_tainted = any(isinstance(n, ast.Name) and n.id in tainted for n in ast.walk(value))
            if reads_clock(value) or uses_tainted:
                for name in names:
                    if name not in tainted:
                        tainted.add(name)
                        changed = True

    def is_budget(expr: ast.AST) -> bool:
        if reads_clock(expr):
            return True
        return any(isinstance(n, ast.Name) and n.id in tainted for n in ast.walk(expr))

    offending = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assert):
            if any(isinstance(cmp, ast.Compare) and is_budget(cmp) for cmp in ast.walk(node)):
                offending.append(node.lineno)
    return offending


@pytest.mark.parametrize("path", TEST_FILES, ids=_rel)
def test_no_wall_clock_budget_runs_by_default(path):
    """No default test compares a clock reading; any timing budget must be gated behind COM_MTA_RACE_PERF."""
    offending = _wall_clock_budget_asserts(_tree(path))
    assert not offending, (
        f"{_rel(path)}:{offending} asserts a wall-clock budget; "
        f"gate it behind the {PERF_VARIABLE} environment variable")


def test_the_wall_clock_guard_catches_split_and_direct_budgets():
    """The guard flags a timing budget whether its clock read is inline or carried through a variable."""
    direct = "import time\ndef test_x():\n    assert time.perf_counter() < 0.5\n"
    split = ("import time\ndef test_x():\n    start = time.perf_counter()\n"
             "    work()\n    elapsed = time.perf_counter() - start\n    assert elapsed < 0.5\n")
    aliased = "from time import monotonic as clk\ndef test_x():\n    t = clk()\n    assert t < 1\n"
    for source in (direct, split, aliased):
        assert _wall_clock_budget_asserts(ast.parse(source)), source
    # A gated budget string and a plain non-timing assert must NOT be flagged.
    clean = ("import time\ndef test_x():\n    rows = compute()\n    assert len(rows) < 10\n"
             "    assert isinstance(rows, list)\n")
    assert _wall_clock_budget_asserts(ast.parse(clean)) == []


ATTRIBUTION_PHRASES = ("co-authored" + "-by", "generated " + "with cl" + "aude", "anthro" + "pic", "cl" + "aude" + ".ai")


def test_no_ai_attribution_anywhere():
    for path in PACKAGE_FILES + TEST_FILES + [os.path.join(ROOT, name) for name in (
        "README.md", "plugin.json", "pyproject.toml", ".github/PROVENANCE.md", "tests/fake_binaryninja/PROVENANCE.md")]:
        with open(path, encoding="utf-8") as handle:
            lowered = handle.read().lower()
        for phrase in ATTRIBUTION_PHRASES:
            assert phrase not in lowered, f"{_rel(path)} mentions {phrase!r}"


def test_no_author_byline_in_the_readme():
    readme = _read("README.md")
    assert "Kazuma Matsumoto" not in readme and "Matsumoto" not in readme
    assert readme.rstrip("\n").endswith("MIT, see [LICENSE](LICENSE).")


def test_readme_credits_prior_art():
    section = _read("README.md").split("\n## Prior art\n", 1)[1].split("\n## ", 1)[0]
    for needle in ("COMRace", "USENIX Security 2022", "Gu et al", "COMRaceConditionSeeker", "hyjun0407",
                   "COMpanion", "Vector 35", "OleView.NET", "NtObjectManager", "James Forshaw",
                   "No code from these projects is used", "not affiliated with or endorsed by"):
        assert needle in section, needle
    import re
    assert re.search(r"\b(the )?(first|only|best) (plugin|tool|extension)\b", _read("README.md"), re.IGNORECASE) is None


def test_third_party_material_carries_its_notice():
    section = _read("README.md").split("\n## License\n", 1)[1]
    for needle in (".github/workflows/release.yml", ".github/PROVENANCE.md", "tests/fake_binaryninja/",
                   "tests/fake_binaryninja/PROVENANCE.md"):
        assert needle in section, needle
    workflow = " ".join(_read(".github/PROVENANCE.md").split())
    assert "https://github.com/Vector35/sample_plugin" in workflow and "copied unmodified" in workflow
    assert "Permission is hereby granted, free of charge" in workflow
    assert "not affiliated with or endorsed by Vector 35" in workflow
    stand_in = " ".join(_read("tests/fake_binaryninja/PROVENANCE.md").split())
    assert "https://github.com/Vector35/binaryninja-api" in stand_in
    assert "Copyright (c) 2015-2026 Vector 35 Inc" in stand_in
    assert "Permission is hereby granted, free of charge" in stand_in
    assert "not affiliated with or endorsed by Vector 35" in stand_in


def test_the_fake_api_is_the_one_under_test():
    import binaryninja

    assert getattr(binaryninja, "FAKE", False)
    assert os.path.abspath(binaryninja.__file__).startswith(os.path.join(ROOT, "tests", "fake_binaryninja"))
