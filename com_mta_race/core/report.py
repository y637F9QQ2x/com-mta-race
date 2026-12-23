"""Compose the analysis and render it.

:func:`analyze` is the top-level entry: it normalises the payload
(:mod:`.normalize`), classifies the apartment model (:mod:`.apartment`), finds
the unprotected read-modify-writes per method (:mod:`.rmw`) and ranks the
racing method pairs (:mod:`.pairs`), and returns a :class:`Report`.  The report
renders to Markdown (for the Binary Ninja report pane), to plain text (for the
log) and to a list of plain rows (for an orchestrator tool).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

from .apartment import Apartment, classify_threading_model
from .normalize import normalize_coclass
from .pairs import RacePair, rank_pairs
from .rmw import RmwFinding, find_rmw

__all__ = ("Report", "analyze", "md_code", "md_text")


def _one_line(value: str) -> str:
    return str(value).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")


def md_text(value: str, *, table: bool = False) -> str:
    """Payload text (a coclass or method name) made safe as plain Markdown text.

    CR/LF become spaces, backticks are escaped so they open no code span, and
    inside a table cell ``|`` is escaped so it adds no column.
    """
    text = _one_line(value).replace("`", "\\`")
    return text.replace("|", "\\|") if table else text


def md_code(value: str, *, table: bool = False) -> str:
    """Payload text rendered as one Markdown code span that it cannot end early.

    The delimiter is one backtick longer than the longest backtick run in the
    text (padded with spaces when the text starts or ends with a backtick), CR/LF
    become spaces, and inside a table cell ``|`` is escaped so it adds no column.
    """
    text = _one_line(value)
    longest = run = 0
    for char in text:
        run = run + 1 if char == "`" else 0
        longest = max(longest, run)
    fence = "`" * (longest + 1)
    if text.startswith("`") or text.endswith("`") or (text.startswith(" ") and text.endswith(" ") and text.strip()):
        text = f" {text} "
    if table:
        text = text.replace("|", "\\|")
    return f"{fence}{text}{fence}"


@dataclass(frozen=True)
class Report:
    """The result of analysing one coclass."""

    coclass: str
    apartment: Apartment
    pairs: Tuple[RacePair, ...]
    rmw: Tuple[RmwFinding, ...]
    method_count: int
    member_count: int
    warnings: Tuple[str, ...]

    @property
    def race_count(self) -> int:
        return len(self.pairs)

    @property
    def high_severity(self) -> int:
        return sum(1 for pair in self.pairs if pair.severity == "high")

    def rows(self) -> List[Dict[str, Any]]:
        """One plain-data row per ranked racing pair (for an orchestrator tool).

        A row carries an ``address`` key (the instruction address of the first
        unprotected store with a known address) only when there is one, so rows built from
        payloads without addresses keep exactly their earlier keys.
        """
        rows: List[Dict[str, Any]] = []
        for pair in self.pairs:
            row: Dict[str, Any] = {
                "coclass": self.coclass,
                "method_a": pair.method_a,
                "method_b": pair.method_b,
                "offset": pair.offset,
                "reflexive": pair.reflexive,
                "severity": pair.severity,
                "access_kind": pair.access_kind,
                "read_modify_write": pair.rmw,
                "rationale": pair.rationale,
            }
            if pair.address is not None:
                row["address"] = pair.address
            rows.append(row)
        return rows

    def summary_line(self) -> str:
        if not self.apartment.concurrent:
            return (
                f"{self.coclass}: not MTA-concurrent ({self.apartment.rationale}); "
                f"{len(self.rmw)} unsynchronised read-modify-write(s) noted but not an MTA race"
            )
        return (
            f"{self.coclass}: {self.race_count} racing method pair(s) "
            f"({self.high_severity} high severity) across {self.method_count} method(s)"
        )

    def plaintext(self) -> str:
        lines = [self.summary_line()]
        for pair in self.pairs:
            at = f", store at {pair.address:#x}" if pair.address is not None else ""
            lines.append(f"  [{pair.severity}] {pair.method_a} / {pair.method_b} @ this+{pair.offset:#x} "
                         f"({pair.access_kind}{', RMW' if pair.rmw else ''}{at})")
        for warning in self.warnings:
            lines.append(f"  note: {warning}")
        return "\n".join(lines)

    def markdown(self) -> str:
        lines = [
            f"# COM MTA shared-state races: {md_text(self.coclass)}",
            "",
            f"- ThreadingModel: {md_code(self.apartment.model.strip() or '(none registered)')}"
            f" -> {'MTA-concurrent' if self.apartment.concurrent else 'serialised (single-threaded apartment)'}",
            f"- {md_text(self.apartment.rationale)}.",
            f"- Methods analysed: {self.method_count}; member accesses: {self.member_count}.",
            "",
        ]
        if not self.apartment.concurrent:
            lines.append("COM serialises this object, so an unsynchronised member access is not an MTA data race.")
            if self.rmw:
                lines.append("")
                lines.append("Unsynchronised read-modify-writes noted (informational, not an MTA race here):")
                lines.append("")
                for finding in self.rmw:
                    lines.append(f"- {md_code(finding.method)} on `this+{finding.offset:#x}`")
        elif not self.pairs:
            lines.append("No racing method pairs found: every conflicting member write is synchronised.")
        else:
            # The store address column appears only when some pair carries one, so
            # payloads without addresses render exactly as before.
            addresses = any(pair.address is not None for pair in self.pairs)
            lines.append(f"## Racing method pairs ({self.race_count})")
            lines.append("")
            if addresses:
                lines.append("| Severity | Offset | Method A | Method B | Conflict | RMW | Store at |")
                lines.append("| --- | --- | --- | --- | --- | --- | --- |")
            else:
                lines.append("| Severity | Offset | Method A | Method B | Conflict | RMW |")
                lines.append("| --- | --- | --- | --- | --- | --- |")
            for pair in self.pairs:
                methods = md_code(pair.method_a, table=True)
                partner = md_code(pair.method_b, table=True)
                if pair.reflexive:
                    partner += " (self)"
                row = (
                    f"| {pair.severity} | `this+{pair.offset:#x}` | {methods} | {partner} | "
                    f"{pair.access_kind} | {'yes' if pair.rmw else 'no'} |"
                )
                if addresses:
                    row += f" {f'`{pair.address:#x}`' if pair.address is not None else '-'} |"
                lines.append(row)
        if self.warnings:
            lines.append("")
            lines.append("## Notes")
            lines.append("")
            for warning in self.warnings:
                lines.append(f"- {warning}")
        return "\n".join(lines)


def analyze(payload: Any) -> Report:
    """Analyse one coclass payload and return its :class:`Report`.

    Raises :class:`~.errors.ParseError` only when the payload is fundamentally
    malformed; bad individual methods or members become warnings on the report.
    """
    normalized = normalize_coclass(payload)
    coclass = normalized.coclass
    apartment = classify_threading_model(coclass.threading_model)
    rmw: List[RmwFinding] = []
    member_count = 0
    for method in coclass.methods:
        member_count += len(method.accesses)
        rmw.extend(find_rmw(method))
    ranked = rank_pairs(coclass, apartment)
    warnings = tuple(normalized.warnings) + tuple(ranked.warnings)
    return Report(
        coclass=coclass.name,
        apartment=apartment,
        pairs=ranked.pairs,
        rmw=tuple(rmw),
        method_count=len(coclass.methods),
        member_count=member_count,
        warnings=warnings,
    )
