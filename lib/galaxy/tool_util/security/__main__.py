"""``python -m galaxy.tool_util.security tool.xml [...]``: print the security review of tools.

Galaxy's reviewed exclusions for its own tools apply to the files of its own tool directories, as they
do in Galaxy, and those of each ``--exclusions`` file apply to every tool. The findings they match are
listed apart, under "excluded".
"""

from __future__ import annotations

import argparse
import json
import sys

from galaxy.tool_util.parser import get_tool_source
from . import (
    Finding,
    review_tool_source,
)
from .charsets import SEVERITIES
from .exclusions import (
    apply_exclusions,
    load_exclusions,
    stock_exclusions,
    stock_tool_path,
)
from .judge import (
    AnthropicJudge,
    judge_report,
)
from .report import describe_reviewers


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m galaxy.tool_util.security", description=__doc__)
    parser.add_argument("tools", nargs="+", help="tool XML files")
    parser.add_argument("--json", action="store_true", help="print one JSON document with all reports")
    parser.add_argument("--min-severity", choices=SEVERITIES, default="info")
    parser.add_argument(
        "--judge",
        action="store_true",
        help="ask Claude whether each vulnerability of medium severity or above is real (needs Anthropic credentials)",
    )
    parser.add_argument(
        "--exclusions",
        action="append",
        default=[],
        metavar="FILE",
        help="also apply the reviewed exclusions of FILE (repeatable); Galaxy's stock exclusions apply to its own tools",
    )
    args = parser.parse_args(argv)
    threshold = SEVERITIES.index(args.min_severity)
    exclusions = [load_exclusions(path) for path in args.exclusions]
    reports = {}
    judge = AnthropicJudge() if args.judge else None
    for path in args.tools:
        tool_source = get_tool_source(path)
        report = review_tool_source(tool_source)
        apply_exclusions(report, [stock_exclusions(), *exclusions] if stock_tool_path(path) else exclusions)
        if judge is not None:
            judge_report(tool_source, report, judge)
        reports[path] = report.to_dict()
        if args.json:
            continue
        print(f"{path} ({' '.join(filter(None, (report.tool_id, report.tool_version)))})")
        for finding in report.sorted():
            if SEVERITIES.index(finding.severity) >= threshold:
                _print_finding(finding)
                if finding.assessment:
                    verdict, reason = finding.assessment["verdict"], finding.assessment["reason"]
                    attack = f" Value: {finding.assessment['attack']}" if finding.assessment.get("attack") else ""
                    print(f"           model says {verdict}: {reason}{attack}")
        for note in report.unanalyzed:
            print(f"  NOTE     {note}")
        excluded = [e for e in report.sorted_excluded() if SEVERITIES.index(e.finding.severity) >= threshold]
        if excluded:
            print("  excluded: reviewed false positives that no check acts on")
            for e in excluded:
                _print_finding(e.finding)
                reviewers = describe_reviewers(e)
                print(f"           excluded{f', reviewed by {reviewers}' if reviewers else ''}: {e.reason}")
    if args.json:
        json.dump(reports, sys.stdout, indent=1)
    return 0


def _print_finding(finding: Finding) -> None:
    where = finding.location + (f":{finding.line}" if finding.line else "")
    if finding.more_lines:
        where += f" (+{len(finding.more_lines)})"
    print(f"  {finding.severity.upper():8} {finding.rule:22} {where:18} {finding.message}")


if __name__ == "__main__":
    sys.exit(main())
