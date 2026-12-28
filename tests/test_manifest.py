from __future__ import annotations

import json
import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALLOWED_TYPES = {"core", "ui", "architecture", "binaryview", "helper", "sync"}
FORBIDDEN_NAME_WORDS = ("binary ninja", "binaryninja", "binja", "plugin", "extension")
VERSION_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)(\.(0|[1-9]\d*))?$")
REQUIRED = {
    "pluginmetadataversion": int,
    "name": str,
    "type": list,
    "api": list,
    "description": str,
    "longdescription": str,
    "license": dict,
    "platforms": list,
    "installinstructions": dict,
    "dependencies": dict,
    "version": str,
    "author": str,
    "minimumbinaryninjaversion": int,
}


@pytest.fixture(scope="module")
def manifest():
    with open(os.path.join(ROOT, "plugin.json"), encoding="utf-8") as handle:
        return json.load(handle)


def _read_bytes(name):
    with open(os.path.join(ROOT, name), "rb") as handle:
        return handle.read()


def test_required_keys_and_types(manifest):
    for key, expected in REQUIRED.items():
        assert key in manifest, key
        assert isinstance(manifest[key], expected), key
        assert not isinstance(manifest[key], bool), key
    assert manifest["pluginmetadataversion"] == 2


def test_name(manifest):
    name = manifest["name"]
    assert name == "COM MTA Shared-State Race Finder"
    assert 0 < len(name) <= 64
    assert not any(word in name.lower() for word in FORBIDDEN_NAME_WORDS)


def test_type_api_and_platforms(manifest):
    assert manifest["type"] == ["helper"] and set(manifest["type"]) <= ALLOWED_TYPES
    assert manifest["api"] == ["python3"]
    assert manifest["platforms"] == ["Darwin", "Linux", "Windows"]
    assert set(manifest["installinstructions"]) == {"Darwin", "Linux", "Windows"}
    assert all(isinstance(text, str) and text for text in manifest["installinstructions"].values())


def test_descriptions(manifest):
    from com_mta_race.plugin import COMMANDS, SETTINGS

    assert manifest["description"] == "Candidate shared-state method pairs in COM classes"
    assert 0 < len(manifest["description"]) <= 50
    long = manifest["longdescription"]
    assert len(long) >= 100
    assert "## Features" in long and "## Usage" in long
    assert "Plugins > COM MTA Race Finder" in long
    for _, name, _, _, _ in COMMANDS:
        assert name.split("\\")[-1] in long, name
    for key, _ in SETTINGS:
        assert key in long, key
    assert re.search(r"\]\((?!https://)", long) is None, "only absolute https links"


def test_version_matches_the_package(manifest):
    from com_mta_race import __version__

    assert manifest["version"] == "1.1.0" == __version__
    assert VERSION_RE.match(manifest["version"])


def test_author_dependencies_and_minimum_version(manifest):
    assert manifest["author"] == "Kazuma Matsumoto"
    assert manifest["minimumbinaryninjaversion"] == 10601
    assert manifest["dependencies"] == {}


def test_license_matches_file(manifest):
    raw = _read_bytes("LICENSE")
    assert b"\r" not in raw, "LICENSE must use LF line endings"
    text = raw.decode("utf-8")
    assert manifest["license"] == {"name": "MIT", "text": text}
    assert text.startswith("MIT License\n\nCopyright (c) 2026 Kazuma Matsumoto\n\nPermission is hereby granted")
    assert 'THE SOFTWARE IS PROVIDED "AS IS"' in text
    assert text.endswith("SOFTWARE.\n")


def test_text_files_use_lf_line_endings():
    for name in ("plugin.json", "LICENSE", "README.md", "pyproject.toml", ".gitignore", ".gitattributes", "__init__.py"):
        assert b"\r" not in _read_bytes(name), name
    assert _read_bytes("plugin.json").endswith(b"}\n")


def test_gitattributes_forces_lf():
    assert _read_bytes(".gitattributes") == b"* text=auto eol=lf\n"


def test_gitignore_entries():
    entries = set(_read_bytes(".gitignore").decode("utf-8").split())
    assert {"__pycache__/", "*.pyc", ".pytest_cache/", "*.bndb", "dist/", "*.egg-info/", ".coverage"} <= entries


def test_root_files_exist():
    for name in ("plugin.json", "LICENSE", "README.md", "__init__.py", "pyproject.toml", ".gitignore",
                 ".gitattributes", ".github/workflows/ci.yml", ".github/workflows/release.yml"):
        assert os.path.isfile(os.path.join(ROOT, name)), name


def test_pyproject_configuration():
    text = _read_bytes("pyproject.toml").decode("utf-8")
    assert text.splitlines()[0] == (
        "# COM MTA Shared-State Race Finder is a Binary Ninja plugin, not an installable Python distribution."
    )
    assert 'include = ["com_mta_race/core/*"]' in text
    assert "[tool.pytest.ini_options]" in text
    assert 'testpaths = ["tests"]' in text
    assert 'addopts = "--import-mode=importlib -q"' in text
    assert 'source = ["com_mta_race/core"]' in text and "branch = true" in text and "fail_under = 90" in text


def test_workflows():
    ci = _read_bytes(".github/workflows/ci.yml").decode("utf-8")
    for needle in ("ubuntu-latest", "windows-latest", '"3.10"', '"3.13"',
                   "python -m coverage run -m pytest tests/", "python -m coverage report"):
        assert needle in ci, needle
    assert "os: [ubuntu-latest, windows-latest]" in ci
    assert 'python-version: ["3.10", "3.11", "3.12", "3.13"]' in ci
    assert "fail-fast: false" in ci
    assert "macos" not in ci.lower()
    release = _read_bytes(".github/workflows/release.yml").decode("utf-8")
    assert "uses: Vector35/plugin_actions@v1" in release and "workflow_dispatch:" in release


def test_installinstructions_use_the_suite_text(manifest):
    expected = "Install via the Extension Manager (Plugins > Manage Extensions)."
    assert manifest["installinstructions"] == {"Darwin": expected, "Linux": expected, "Windows": expected}


def test_plugin_json_is_canonically_formatted(manifest):
    raw = _read_bytes("plugin.json")
    assert not raw.startswith(b"\xef\xbb\xbf"), "plugin.json must not start with a BOM"
    canonical = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    assert raw == canonical.encode("utf-8")
