"""Compare the static security review of two sets of tools: what a change introduced, cleared and changed.

Each side is a directory or tool file (reviewed now), a git revision (git:<repo path>@<rev>[:<subdir>], archived
into a private temporary directory with no git configuration applied), or a saved JSON document: a scan, or the
output of galaxy-tool-security-review --json. Tools are matched by id and version, and findings by rule, place
and the inputs they read, so a finding that only moved to another line is unchanged. The exit code is 1 when
--fail-on-introduced is met (a tool that can no longer be reviewed, or a new
error, also meets it), 2 on a usage error, and 0 otherwise.
"""

from __future__ import annotations

import argparse
import sys

from .charsets import SEVERITIES
from .directory import (
    diff_scans,
    gate_failures,
    load_scan,
    offline_patch_database,
)
from .render import print_diff


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="galaxy-tool-security-diff", description=__doc__)
    parser.add_argument("before", help="directory, tool file, git:<repo>@<rev>[:<subdir>], or JSON scan or review")
    parser.add_argument("after", help="as BEFORE")
    parser.add_argument("--json", action="store_true", help="print the diff as JSON (galaxy-tool-security-diff)")
    parser.add_argument(
        "--tool-patch-path",
        action="append",
        dest="tool_patch_paths",
        help="tool patch collection to apply on both sides before reviewing (repeatable, in order); every op is"
        " applied. Saved JSON sides are compared as they were saved.",
    )
    parser.add_argument(
        "--fail-on-introduced",
        nargs="?",
        const="info",
        choices=SEVERITIES,
        metavar="SEVERITY",
        help="exit 1 when a finding at or above SEVERITY (default: any) is new or went up to it, when a tool"
        " reviewed before can no longer be reviewed, or when a path has a new error",
    )
    parser.add_argument("--rule", action="append", default=[], help="compare only this rule's findings (repeatable)")
    parser.add_argument("--tool-id", action="append", default=[], help="compare only tools whose id matches this glob")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    patch_db = None
    if args.tool_patch_paths:
        try:
            patch_db = offline_patch_database(args.tool_patch_paths)
        except ValueError as e:
            parser.error(str(e))
    try:
        before = load_scan(args.before, patch_db=patch_db)
        after = load_scan(args.after, patch_db=patch_db)
    except Exception as e:
        print(f"galaxy-tool-security-diff: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    diff = diff_scans(before, after, rules=args.rule, tool_ids=args.tool_id)
    if args.json:
        sys.stdout.write(diff.model_dump_json(indent=1) + "\n")
    else:
        print_diff(diff)
    if args.fail_on_introduced and (failures := gate_failures(diff, args.fail_on_introduced)):
        for failure in failures:
            print(f"galaxy-tool-security-diff: {failure}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
