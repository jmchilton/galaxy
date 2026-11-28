"""Text output of the tool security tools: scans, summaries and diffs.

Each ``print_*`` writes to ``file`` (stdout by default), so planemo can reuse the output or render the models its
own way. The output names findings of tools: do not paste it into a public issue for a tool that is not fixed.
"""

from __future__ import annotations

import sys
from typing import TextIO

from .assessment import (
    FindingModel,
    ToolAssessment,
)
from .charsets import SEVERITIES
from .directory import (
    ScanDiff,
    ScanDocument,
    ScanSummary,
)


def _out(file: TextIO | None) -> TextIO:
    return file or sys.stdout


def finding_line(finding: FindingModel) -> str:
    where = finding.location + (f":{finding.line}" if finding.line else "")
    if finding.more_lines:
        where += f" (+{len(finding.more_lines)})"
    return f"{finding.severity.upper():8} {finding.rule:22} {where:18} {finding.message}"


def _label(a: ToolAssessment) -> str:
    return " ".join(part for part in (a.tool_id, a.version) if part)


def print_scan(scan: ScanDocument, *, min_severity: str = "info", file: TextIO | None = None) -> None:
    """Each tool of a scan with its status, patch states and findings at or above ``min_severity``."""
    out = _out(file)
    threshold = SEVERITIES.index(min_severity)
    for tool in scan.tools:
        a = tool.assessment
        print(f"{tool.path} ({_label(a)}) {a.status}" + (f": {a.exclusion}" if a.exclusion else ""), file=out)
        for state in a.patches:
            print(f"  PATCH    {state.state:22} {state.kind:18} {state.key}", file=out)
        for finding in a.review.findings if a.review else []:
            if SEVERITIES.index(finding.severity) >= threshold:
                print(f"  {finding_line(finding)}", file=out)
        for code in a.codes:
            print(f"  NOTE     {code}", file=out)
        for note in a.notes:
            print(f"  NOTE     {note}", file=out)
    for error in scan.errors:
        print(f"{error.path}\n  ERROR    {error.error}", file=out)


def print_summary(summary: ScanSummary, *, file: TextIO | None = None) -> None:
    """Counts by rule and severity, code, patch state and disposition, then the worst tools."""
    out = _out(file)
    print(f"{summary.tools} tools reviewed, {summary.errors} not reviewed", file=out)
    if summary.by_severity:
        print("findings by severity: " + _counts(summary.by_severity), file=out)
    if summary.by_rule:
        print("findings by rule:", file=out)
        for rule, counts in summary.by_rule.items():
            print(f"  {rule:26} {_counts(counts)}", file=out)
    for title, counts in (
        ("tools by code", summary.by_code),
        ("tools by patch state", summary.by_patch_state),
        ("tools by disposition", {k: v for k, v in summary.assessments.by_disposition.items() if v}),
        ("tools by status", {k: v for k, v in summary.assessments.by_status.items() if v}),
    ):
        if counts:
            print(f"{title}:", file=out)
            for name, count in counts.items():
                print(f"  {name:26} {count}", file=out)
    if summary.worst:
        print("worst tools:", file=out)
        for tool in summary.worst:
            severity = (tool.max_severity or "").upper()
            print(f"  {severity:8} {tool.findings:3} findings  {tool.path} ({tool.tool_id} {tool.version})", file=out)


def _counts(counts: dict[str, int]) -> str:
    return ", ".join(f"{name} {count}" for name, count in counts.items())


def print_diff(diff: ScanDiff, *, file: TextIO | None = None) -> None:
    """Each tool that changed, with what it introduced, cleared and changed, then the totals."""
    out = _out(file)
    for tool in diff.tools:
        path = tool.after_path or tool.before_path
        print(f"{tool.status.upper():8} {tool.tool_id} {tool.version or ''} ({path})", file=out)
        for label, findings in (("NEW", tool.introduced), ("CLEARED", tool.cleared)):
            for finding in findings:
                print(f"  {label:8} {finding_line(finding)}", file=out)
        for change in tool.changed:
            print(
                f"  CHANGED  {change.before.severity.upper()} -> {finding_line(change.after)}",
                file=out,
            )
        for code in tool.codes_added:
            print(f"  NEW      NOTE     {code}", file=out)
        for code in tool.codes_removed:
            print(f"  CLEARED  NOTE     {code}", file=out)
    t = diff.totals
    print(
        f"{t.tools_added} tools added, {t.tools_removed} removed, {t.tools_changed} changed; findings"
        f" {t.introduced} new, {t.cleared} cleared, {t.changed} changed in severity; codes {t.codes_added} new,"
        f" {t.codes_removed} cleared",
        file=out,
    )
    for side, errors in (("before", diff.errors_before), ("after", diff.errors_after)):
        for error in errors:
            print(f"{side}: {error.path}\n  ERROR    {error.error}", file=out)


__all__ = (
    "finding_line",
    "print_diff",
    "print_scan",
    "print_summary",
)
