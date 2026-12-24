"""Binary Ninja registration for the COM MTA Shared-State Race Finder.

Two commands drive the same analysis:

* **Find MTA Shared-State Races...** scans every candidate coclass in the view.
* **Find MTA Races for This Coclass...** is a function command: it analyses the
  coclass of the ``this`` pointer of the function under the cursor.

Both ask which apartment (ThreadingModel) to assume, defaulting to the setting,
because the registered model is not always recoverable from a stripped binary;
a headless caller (for example bn-orchestrator-mcp) can pass the registered
value in the analysis data instead.
The scan itself runs in a cancellable background task with progress text, and
the report is shown on the main thread when it finishes.
:func:`register` is idempotent; the package entry point calls it once.
"""

from __future__ import annotations

import functools
import json
import traceback
from typing import Any, Callable, Dict, List, Optional, Tuple

import binaryninja as bn

from . import bn_adapter as adapter
from .core.errors import ComMtaRaceError
from .core.report import md_code, md_text

__all__ = ["COMMANDS", "MENU", "SETTINGS", "cmd_scan_function", "cmd_scan_view", "register"]

TITLE = "COM MTA Race Finder"
MENU = "COM MTA Race Finder\\"
SETTINGS_GROUP = "com_mta_race"
SETTING_MODEL = "com_mta_race.defaultThreadingModel"
MODEL_CHOICES: Tuple[str, ...] = ("Both", "Free", "Neutral", "Apartment", "Main", "Unknown")
_IGNORED_SCOPES = ["SettingsProjectScope", "SettingsResourceScope"]

SETTINGS: Tuple[Tuple[str, dict], ...] = (
    (
        SETTING_MODEL,
        {
            "title": "Assumed ThreadingModel",
            "type": "string",
            "default": "Both",
            "enum": list(MODEL_CHOICES),
            "enumDescriptions": [
                "Both: runs in the caller's apartment, so reachable from the MTA (default).",
                "Free: runs in the MTA.",
                "Neutral: the neutral apartment, entered by any thread.",
                "Apartment: single-threaded apartment, which COM serialises.",
                "Main: the main single-threaded apartment, which COM serialises.",
                "Unknown: treat the model as unknown and report conservatively.",
            ],
            "description": "The apartment model to assume for a coclass when its registered ThreadingModel is "
            "not supplied. Both, Free and Neutral can race in the MTA; Apartment and Main are serialised.",
            "ignore": _IGNORED_SCOPES,
        },
    ),
)

_REGISTERED = False


def _ui() -> bool:
    try:
        return bool(bn.core_ui_enabled())
    except Exception:
        return False


def _message(text: str, icon: Any = None) -> None:
    adapter.log_info(text) if icon is None else adapter.log_error(text)
    if _ui():
        try:
            bn.show_message_box(
                TITLE, text, bn.MessageBoxButtonSet.OKButtonSet,
                icon if icon is not None else bn.MessageBoxIcon.InformationIcon,
            )
        except Exception:
            adapter.log_error(f"could not show a message box:\n{traceback.format_exc()}")


def _error(text: str) -> None:
    _message(text, bn.MessageBoxIcon.ErrorIcon)


def _show(bv: Any, title: str, markdown: str) -> None:
    if _ui():
        try:
            bv.show_markdown_report(title, markdown, markdown)
            return
        except Exception:
            adapter.log_error(f"could not show a report:\n{traceback.format_exc()}")
    adapter.log_info(markdown)


def _model_default() -> str:
    try:
        value = bn.Settings().get_string(SETTING_MODEL)
    except Exception:
        value = ""
    return value if value in MODEL_CHOICES else "Both"


def _choose_model() -> Optional[str]:
    """Ask which ThreadingModel to assume; without a UI, use the default setting."""
    default = _model_default()
    if not _ui():
        return default
    try:
        index = bn.get_choice_input(
            "Assume which ThreadingModel for the coclasses?", TITLE, list(MODEL_CHOICES)
        )
    except Exception:
        return default
    if index is None:
        return None
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(MODEL_CHOICES):
        return default
    return MODEL_CHOICES[index]


def _needs_section(report: Any) -> bool:
    """True when a coclass's report has something to show: pairs, notes, or noted non-MTA RMWs."""
    return bool(report.pairs or report.warnings or (not report.apartment.concurrent and report.rmw))


def _quiet_verdict(report: Any) -> str:
    """The ThreadingModel and verdict of a coclass without racing pairs, for the summary list."""
    model = md_code(report.apartment.model.strip() or "(none registered)")
    if report.apartment.concurrent:
        return f"ThreadingModel {model}, MTA-concurrent, every conflicting member write is synchronised"
    return f"ThreadingModel {model}, single-threaded apartment that COM serialises"


def _combined_report(reports: List[Any], scope: str, note: str = "", full: bool = False) -> str:
    """One Markdown page for several coclasses.

    Coclasses with the most high-severity pairs come first (then the most
    pairs).  A coclass with nothing to show (no pairs, no notes, no noted
    non-MTA read-modify-writes) is listed in a summary, grouped by its
    ThreadingModel and verdict, instead of a full section; any coclass that
    carries notes, such as a truncation note, keeps its full section.  With
    ``full`` (the single-coclass command) every coclass gets its full section.
    """
    racing = [report for report in reports if report.pairs]
    lines = [
        f"# COM MTA shared-state races: {md_text(scope)}",
        "",
        f"Analysed {len(reports)} coclass(es); {len(racing)} have racing method pairs.",
        "",
    ]
    if note:
        lines.extend([f"**Note:** {note}", ""])
    shown = sorted(
        (report for report in reports if full or _needs_section(report)),
        key=lambda report: (-report.high_severity, -report.race_count),
    )
    quiet = [report for report in reports if not full and not _needs_section(report)]
    for report in shown:
        lines.append(report.markdown())
        lines.append("")
    if quiet:
        groups: Dict[str, List[Any]] = {}
        for report in quiet:
            groups.setdefault(_quiet_verdict(report), []).append(report)
        lines.append(f"## Coclasses without racing pairs ({len(quiet)})")
        lines.append("")
        for verdict, members in groups.items():
            names = ", ".join(md_code(report.coclass) for report in members)
            lines.append(f"- {verdict}: {names}")
        lines.append("")
    return "\n".join(lines)


CANCELLED_NOTE = "the scan was cancelled; only the functions examined before cancellation are reported."


def _run(bv: Any, scope: str, reports: List[Any], note: str = "", full: bool = False) -> None:
    if note:
        adapter.log_warn(f"{scope}: {note}")
    if not reports:
        _message(
            f"No candidate coclasses found in {scope} (no function whose first parameter is a pointer "
            f"makes this-relative member accesses)." + (f" Note: {note}" if note else "")
        )
        return
    for report in reports:
        adapter.log_info(report.plaintext())
    _show(bv, f"{TITLE}: {scope}", _combined_report(reports, scope, note, full))


class _ScanTask(bn.BackgroundTaskThread):
    """Run the scan off the UI thread, with progress text and cancellation."""

    def __init__(self, bv: Any, scope: str, model: str, only_coclass: Optional[str] = None) -> None:
        bn.BackgroundTaskThread.__init__(self, f"{TITLE}: scanning {scope}...", True)
        self.bv = bv
        self.scope = scope
        self.model = model
        self.only_coclass = only_coclass
        self.reports: Optional[List[Any]] = None

    def _progress(self, done: int, total: int) -> None:
        self.progress = f"{TITLE}: scanning {self.scope} ({done} of {total} functions)..."

    def run(self) -> None:
        try:
            view_notes: List[str] = []
            reports = adapter.analyze_view(
                self.bv, self.model, should_stop=lambda: self.cancelled, progress=self._progress,
                only_coclass=self.only_coclass, view_notes=view_notes,
            )
            notes = list(view_notes) + ([CANCELLED_NOTE] if self.cancelled else [])
            note = "; ".join(notes)
            full = self.only_coclass is not None
            self.reports = reports
            bn.execute_on_main_thread(lambda: _run(self.bv, self.scope, reports, note, full))
        except ComMtaRaceError as exc:
            bn.execute_on_main_thread(lambda exc=exc: _error(f"{TITLE}: {exc}"))
        except Exception as exc:
            adapter.log_error(f"{TITLE} scan failed unexpectedly:\n{traceback.format_exc()}")
            bn.execute_on_main_thread(lambda exc=exc: _error(f"{TITLE} scan failed unexpectedly: {exc}"))


def _start(bv: Any, scope: str, model: str, only_coclass: Optional[str] = None) -> Optional[List[Any]]:
    """Start the background scan; returns its reports when it already finished (a synchronous run), else None."""
    task = _ScanTask(bv, scope, model, only_coclass)
    task.start()
    return task.reports


def cmd_scan_view(bv: Any) -> Optional[List[Any]]:
    """Scan every candidate coclass in the view for MTA shared-state races."""
    model = _choose_model()
    if model is None:
        return None
    return _start(bv, "whole view", model)


def cmd_scan_function(bv: Any, func: Any) -> Optional[List[Any]]:
    """Analyse the coclass of the function under the cursor."""
    found = adapter.coclass_of(func)
    if found is None:
        _message("This function does not take a this pointer as its first argument, so it names no coclass.")
        return None
    coclass = found[0]
    model = _choose_model()
    if model is None:
        return None
    return _start(bv, f"coclass {coclass}", model, only_coclass=coclass)


def _guarded(title: str, action: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(action)
    def wrapper(*args: Any) -> Any:
        try:
            return action(*args)
        except ComMtaRaceError as exc:
            _error(f"{title}: {exc}")
        except Exception as exc:
            adapter.log_error(f"{title} failed unexpectedly:\n{traceback.format_exc()}")
            _error(f"{title} failed unexpectedly: {exc}")
        return None

    return wrapper


def _guard(predicate: Callable[..., bool]) -> Callable[..., bool]:
    @functools.wraps(predicate)
    def wrapper(*args: Any) -> bool:
        try:
            return bool(predicate(*args))
        except Exception:
            return False

    return wrapper


@_guard
def _valid_view(bv: Any) -> bool:
    return bv is not None


@_guard
def _valid_function(bv: Any, func: Any) -> bool:
    return bv is not None and func is not None and isinstance(getattr(func, "start", None), int)


#: ``(context, menu path, description, action, is_valid)`` for every command, in menu order.
COMMANDS: Tuple[Tuple[str, str, str, Callable[..., Any], Callable[..., bool]], ...] = (
    (
        "view",
        MENU + "Find MTA Shared-State Races...",
        "Rank the thread-unsafe method pairs of every COM coclass in this binary",
        cmd_scan_view,
        _valid_view,
    ),
    (
        "function",
        MENU + "Find MTA Races for This Coclass...",
        "Rank the thread-unsafe method pairs of the coclass this function belongs to",
        cmd_scan_function,
        _valid_function,
    ),
)

_REGISTRARS = {"view": "register", "function": "register_for_function"}


def _register_settings() -> None:
    settings = bn.Settings()
    settings.register_group(SETTINGS_GROUP, TITLE)
    for key, properties in SETTINGS:
        if not settings.register_setting(key, json.dumps(properties)) and not settings.contains(key):
            adapter.log_warn(f"could not register the setting {key}")


def register() -> bool:
    """Register the settings and commands once; later calls do nothing and return False."""
    global _REGISTERED
    if _REGISTERED:
        return False
    _REGISTERED = True
    try:
        _register_settings()
    except Exception as exc:
        adapter.log_warn(f"settings unavailable, using defaults: {exc}")
    for context, name, description, action, is_valid in COMMANDS:
        getattr(bn.PluginCommand, _REGISTRARS[context])(name, description, _guarded(name, action), is_valid)
    return True
