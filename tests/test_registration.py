"""The plugin entry point must work under whatever folder name Binary Ninja chooses."""

from __future__ import annotations

import importlib.util
import os
import sys
import uuid

import binaryninja as bn
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPECTED = [
    ("view", "COM MTA Race Finder\\Find MTA Shared-State Races..."),
    ("function", "COM MTA Race Finder\\Find MTA Races for This Coclass..."),
]


def _load_root(name: str):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "__init__.py"), submodule_search_locations=[ROOT])
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def package_name():
    name = "installed_" + uuid.uuid4().hex[:12]
    yield name
    for key in [key for key in sys.modules if key == name or key.startswith(name + ".")]:
        del sys.modules[key]


def _plugin(package_name: str):
    return sys.modules[f"{package_name}.com_mta_race.plugin"]


def test_registers_under_a_random_package_name(package_name):
    _load_root(package_name)
    assert [(entry["kind"], entry["name"]) for entry in bn.PluginCommand.registered] == EXPECTED
    assert _plugin(package_name)._REGISTERED is True
    assert bn.Settings.groups == {"com_mta_race": "COM MTA Race Finder"}
    assert set(bn.Settings.schema) == {"com_mta_race.defaultThreadingModel"}
    assert not bn.logs("warn") and not bn.logs("error")
    for module in ("com_mta_race", "com_mta_race.plugin", "com_mta_race.bn_adapter", "com_mta_race.core.report"):
        assert f"{package_name}.{module}" in sys.modules


def test_settings_have_their_documented_defaults(package_name):
    _load_root(package_name)
    settings = bn.Settings()
    assert settings.get_string("com_mta_race.defaultThreadingModel") == "Both"
    for properties in bn.Settings.schema.values():
        assert properties["ignore"] == ["SettingsProjectScope", "SettingsResourceScope"]


def test_a_second_register_call_is_a_no_op(package_name):
    _load_root(package_name)
    plugin = _plugin(package_name)
    registered = list(bn.PluginCommand.registered)
    assert plugin.register() is False
    assert bn.PluginCommand.registered == registered


def test_a_rejected_setting_is_logged(package_name, monkeypatch):
    monkeypatch.setattr(bn.Settings, "register_setting", lambda self, key, properties: False)
    monkeypatch.setattr(bn.Settings, "contains", lambda self, key: False)
    _load_root(package_name)
    assert len(bn.logs("warn", "could not register the setting")) == 1
    assert len(bn.PluginCommand.registered) == 2


def test_a_missing_binaryninja_module_is_tolerated(package_name, monkeypatch):
    monkeypatch.setitem(sys.modules, "binaryninja", None)
    _load_root(package_name)
    assert bn.PluginCommand.registered == []
    assert f"{package_name}.com_mta_race.plugin" not in sys.modules


def test_import_errors_inside_the_plugin_are_not_hidden(package_name, monkeypatch):
    monkeypatch.setitem(sys.modules, f"{package_name}.com_mta_race.core.pairs", None)
    with pytest.raises(ImportError, match="core.pairs"):
        _load_root(package_name)
    assert bn.PluginCommand.registered == []


def test_the_entry_point_imported_as_a_plain_module_is_silent():
    spec = importlib.util.spec_from_file_location("__init__", os.path.join(ROOT, "__init__.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    assert not module.__package__
    spec.loader.exec_module(module)
    assert bn.PluginCommand.registered == []


def test_registered_callbacks_never_raise(package_name):
    _load_root(package_name)
    broken = object()
    for entry in bn.PluginCommand.registered:
        assert hasattr(entry["action"], "__wrapped__"), entry["name"]
        assert entry["is_valid"](broken, broken) is False
        entry["action"](broken, broken)  # reported, never raised
