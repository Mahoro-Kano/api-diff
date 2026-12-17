"""Output formatters: text, markdown and JSON."""

from __future__ import annotations

import json
from typing import List

from .models import Change, DiffResult, Severity

FORMATS = ("text", "markdown", "json")

_RESET = "\033[0m"
_COLORS = {
    "red": "\033[31m",
    "green": "\033[32m",
    "yellow": "\033[33m",
    "cyan": "\033[36m",
    "bold": "\033[1m",
    "dim": "\033[2m",
}


class _Painter:
    def __init__(self, enabled: bool):
        self.enabled = enabled

    def __call__(self, text: str, *styles: str) -> str:
        if not self.enabled or not styles:
            return text
        return "".join(_COLORS[s] for s in styles) + text + _RESET


def _title(result: DiffResult) -> str:
    kind = "OpenAPI/Swagger spec" if result.kind == "spec" else "API response"
    return "api-diff %s comparison: %s -> %s" % (kind, result.old_source, result.new_source)


def _select(result: DiffResult, only_breaking: bool) -> List[Change]:
    return result.breaking_changes if only_breaking else result.sorted_changes()


def format_text(result: DiffResult, color: bool = False, only_breaking: bool = False) -> str:
    paint = _Painter(color)
    lines: List[str] = [paint(_title(result), "bold"), ""]
    changes = _select(result, only_breaking)
    if not changes:
        lines.append(paint("No changes detected." if not result.changes else "No breaking changes detected.", "green"))
    groups = [(Severity.BREAKING, "BREAKING CHANGES", "red")]
    if not only_breaking:
        groups.append((Severity.NON_BREAKING, "NON-BREAKING CHANGES", "yellow"))
    for severity, label, style in groups:
        group = [c for c in changes if c.severity == severity]
        if not group:
            continue
        lines.append(paint("%s (%d)" % (label, len(group)), style, "bold"))
        for c in group:
            marker = "x" if severity == Severity.BREAKING else "+"
            lines.append("  %s %s  %s" % (paint(marker, style), paint(c.location, "cyan"), paint("[%s]" % c.code, "dim")))
            lines.append("      %s" % c.message)
        lines.append("")
    summary = "Summary: %d breaking, %d non-breaking" % (len(result.breaking_changes), len(result.non_breaking_changes))
    lines.append(paint(summary, "red" if result.has_breaking else "green", "bold"))
    return "\n".join(lines) + "\n"


def _md_escape(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def format_markdown(result: DiffResult, only_breaking: bool = False) -> str:
    lines: List[str] = ["# " + _title(result), ""]
    nb, nn = len(result.breaking_changes), len(result.non_breaking_changes)
    verdict = "**Breaking changes detected**" if result.has_breaking else "**No breaking changes**"
    lines.append("%s - %d breaking, %d non-breaking" % (verdict, nb, nn))
    lines.append("")
    changes = _select(result, only_breaking)
    if not changes:
        lines.append("No changes detected." if not result.changes else "No breaking changes detected.")
        return "\n".join(lines) + "\n"
    groups = [(Severity.BREAKING, "Breaking changes")]
    if not only_breaking:
        groups.append((Severity.NON_BREAKING, "Non-breaking changes"))
    for severity, label in groups:
        group = [c for c in changes if c.severity == severity]
        if not group:
            continue
        lines.append("## %s (%d)" % (label, len(group)))
        lines.append("")
        lines.append("| Location | Code | Description |")
        lines.append("| --- | --- | --- |")
        for c in group:
            lines.append("| `%s` | `%s` | %s |" % (_md_escape(c.location), c.code, _md_escape(c.message)))
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def format_json(result: DiffResult, only_breaking: bool = False) -> str:
    return json.dumps(result.to_dict(only_breaking=only_breaking), indent=2, ensure_ascii=False, default=str) + "\n"


def format_result(result: DiffResult, fmt: str = "text", color: bool = False, only_breaking: bool = False) -> str:
    if fmt == "text":
        return format_text(result, color=color, only_breaking=only_breaking)
    if fmt == "markdown":
        return format_markdown(result, only_breaking=only_breaking)
    if fmt == "json":
        return format_json(result, only_breaking=only_breaking)
    raise ValueError("unknown format: %s" % fmt)


__all__ = ["FORMATS", "format_result", "format_text", "format_markdown", "format_json"]
