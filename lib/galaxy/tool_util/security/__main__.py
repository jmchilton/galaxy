"""Print the static security review of Galaxy tools: tool files, or directories searched for them.

Only XML tools are reviewed. A tool that fails to load or review, a tool that is not XML, and a directory with no
tools are each listed with an error. A tool reached through several paths is reviewed once, under the first.
With --tool-patch-path, each tool is reviewed before and after its tool patches and reported as patched.
The exit code is 1 when a path has an error, when --fail-on is met, or when a patch introduces or worsens a
finding or adds a NOTE line; 0 otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from typing import Any

from galaxy.tool_util.patches import (
    key_from_ids,
    ToolPatchDatabase,
)
from .charsets import (
    at_or_above,
    SEVERITIES,
)
from .classify import (
    Classification,
    classify,
    Uncheckable,
)
from .directory import (
    assess_reviewed,
    identify,
    NO_TOOLS,
    NOT_XML,
    NotReviewed,
    offline_patch_database,
    reviews,
    ScanDocument,
    ScanError,
    ScannedTool,
    summarize,
)
from .patch_review import (
    note_lines,
    PatchReview,
    report_dict,
)
from .render import print_summary
from .report import (
    Finding,
    Report,
)

UNCHECKABLE = "uncheckable"
UNCHECKED = "unchecked"
MISMATCH = "mismatch"
UNCLEARED = "uncleared"
SUMMARY_KEY = "__summary__"


@dataclass(frozen=True)
class FailOn:
    """The --fail-on conditions: a severity, and whether codes, unchecked locations or patch states fail."""

    severity: str | None = None
    uncheckable: bool = False
    unchecked: bool = False
    mismatch: bool = False
    uncleared: bool = False

    @classmethod
    def parse(cls, values: list[str]) -> FailOn:
        severity = min((v for v in values if v in SEVERITIES), key=SEVERITIES.index, default=None)
        return cls(
            severity,
            uncheckable=UNCHECKABLE in values,
            unchecked=UNCHECKED in values,
            mismatch=MISMATCH in values,
            uncleared=UNCLEARED in values,
        )

    def met(self, report: Report, classification: Classification) -> bool:
        if self.severity is not None and any(at_or_above(f.severity, self.severity) for f in report.findings):
            return True
        return (self.uncheckable and bool(classification.codes)) or (
            self.unchecked and bool(classification.unchecked_locations)
        )

    def patch_met(self, review: PatchReview) -> bool:
        """A patched tool fails when its patches regress it, and on a mismatch or nothing cleared when asked."""
        return review.regressed or (self.mismatch and review.mismatched) or (self.uncleared and review.uncleared)


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    patch_db = _patch_database(parser, args)
    threshold = SEVERITIES.index(args.min_severity)
    fail_on = FailOn.parse(args.fail_on)
    reports: dict[str, dict[str, Any]] = {}
    scan = ScanDocument(source=" ".join(args.tools)) if args.summary else None
    failed = False
    for path, result in reviews(args.tools, patch_db, args.guid):
        if isinstance(result, NotReviewed):
            failed = True
            reports[path] = _not_reviewed_dict(result)
            if scan is not None:
                tool_id, version = identify(result.tool_source)
                scan.errors.append(ScanError(path=path, error=result.error, tool_id=tool_id, version=version))
            if not args.json:
                print(f"{path}\n  ERROR    {result.error}")
            continue
        if scan is not None:
            scan.tools.append(ScannedTool(path=path, assessment=assess_reviewed(path, result)))
        report = result.report
        tool_version = result.tool_source.parse_version()
        classification = classify(report)
        reports[path] = {"tool_id": report.tool_id, "tool_version": tool_version, **report_dict(report, classification)}
        review = result.patch_review
        if review is not None:
            reports[path].update(review.to_dict())
        if fail_on.met(report, classification) or (review is not None and fail_on.patch_met(review)):
            failed = True
        if not args.json:
            _print_report(path, tool_version, report, threshold, classification, review)
    summary = summarize(scan) if scan is not None else None
    if args.json:
        document: dict[str, Any] = dict(reports)
        if summary is not None:
            document[SUMMARY_KEY] = summary.model_dump(mode="json")
        json.dump(document, sys.stdout, indent=1)
    elif summary is not None:
        print()
        print_summary(summary)
    return 1 if failed else 0


def _not_reviewed_dict(result: NotReviewed) -> dict[str, Any]:
    tool_id, tool_version = identify(result.tool_source)
    return {
        "tool_id": tool_id,
        "tool_version": tool_version,
        "error": result.error,
        "codes": [Uncheckable.REVIEW_FAILED],
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="galaxy-tool-security-review", description=__doc__)
    parser.add_argument("tools", nargs="+", help="tool files, or directories to search for tools recursively")
    parser.add_argument("--json", action="store_true", help="print one JSON document with all reports")
    parser.add_argument(
        "--summary",
        action="store_true",
        help="also print counts by rule and severity, code, patch state and disposition, and the worst tools; with"
        f" --json, under the top-level key {SUMMARY_KEY!r}",
    )
    parser.add_argument(
        "--min-severity",
        choices=SEVERITIES,
        default="info",
        help="hide findings below this severity in the text output, CLEARED lines included; NEW lines are always"
        " shown (--json and --fail-on see every finding)",
    )
    parser.add_argument(
        "--fail-on",
        action="append",
        choices=(*SEVERITIES, UNCHECKABLE, UNCHECKED, MISMATCH, UNCLEARED),
        default=[],
        help="exit 1 when any finding, vulnerability or capability, is at or above this severity; with"
        f" '{UNCHECKABLE}' when a tool has an uncheckable code; with '{UNCHECKED}' when a"
        " tool has an unchecked location (uncheckable_locations), templates the review did not analyse included;"
        f" with '{MISMATCH}' when a security tool patch of a tool does not match it, and with '{UNCLEARED}' when"
        " one applies but the patches clear no finding (both need --tool-patch-path);"
        " repeatable",
    )
    parser.add_argument(
        "--tool-patch-path",
        action="append",
        dest="tool_patch_paths",
        help="tool patch collection to review each tool before and after (repeatable, in order); every op is applied",
    )
    parser.add_argument(
        "--guid",
        help="Tool Shed guid of the one tool file reviewed, to match its shed patch key (needs --tool-patch-path)",
    )
    return parser


def _patch_database(parser: argparse.ArgumentParser, args: argparse.Namespace) -> ToolPatchDatabase | None:
    """The --tool-patch-path database, after checking the options that need it."""
    paths = args.tool_patch_paths
    if not paths:
        needs = [("--guid", args.guid)] + [(f"--fail-on {c}", c in args.fail_on) for c in (MISMATCH, UNCLEARED)]
        for option, given in needs:
            if given:
                parser.error(f"{option} needs --tool-patch-path")
        return None
    if args.guid and (len(args.tools) != 1 or os.path.isdir(args.tools[0])):
        parser.error("--guid needs exactly one tool file")
    if args.guid and key_from_ids(args.guid, None, None) is None:
        parser.error("--guid is not a Tool Shed guid (<tool shed>/repos/<owner>/<repo>/<tool id>/<version>)")
    try:
        return offline_patch_database(paths)
    except ValueError as e:
        parser.error(str(e))


def _print_report(
    path: str,
    tool_version: str | None,
    report: Report,
    threshold: int,
    classification: Classification,
    review: PatchReview | None = None,
) -> None:
    print(f"{path} ({' '.join(part for part in (report.tool_id, tool_version) if part)})")
    if review is not None:
        _print_patch_review(review, threshold)
    for finding in report.sorted():
        if SEVERITIES.index(finding.severity) < threshold:
            continue
        print(f"  {_finding_line(finding)}")
    for _, note in note_lines(report, classification):
        print(f"  NOTE     {note}")


def _print_patch_review(review: PatchReview, threshold: int) -> None:
    for state in review.states:
        print(f"  PATCH    {state.state:22} {state.kind:18} {state.key}")
    cleared = [f for f in review.cleared if SEVERITIES.index(f.severity) >= threshold]
    # NEW is not filtered: any of it fails the run.
    for label, findings in (("CLEARED", cleared), ("NEW", review.introduced)):
        for finding in findings:
            print(f"  {label:8} {_finding_line(finding)}")
    for note in review.notes_added:
        print(f"  NEW      NOTE     {note}")


def _finding_line(finding: Finding) -> str:
    return f"{finding.severity.upper():8} {finding.rule:22} {_where(finding):18} {finding.message}"


def _where(finding: Finding) -> str:
    where = finding.location + (f":{finding.line}" if finding.line else "")
    if finding.more_lines:
        where += f" (+{len(finding.more_lines)})"
    return where


__all__ = ("main", "NO_TOOLS", "NOT_XML")

if __name__ == "__main__":
    sys.exit(main())
