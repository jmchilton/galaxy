"""``galaxy-tool-security-report``: a JSON document of the outstanding static findings of a configured toolbox.

It finds every tool the configuration loads (tool confs, Tool Shed confs, data managers, bundled and hidden tools,
and datatype converters with ``--converters``) as the tool source store populator does, patches each with the
configured tool patches as the eager toolbox does, and reviews the patched source, leaving out what the reviews
at load leave out. The document is built of the same :class:`~galaxy.tool_util.security.assessment.ToolAssessment`
the admin API serves, so ``jq`` filters work on both. It needs no running Galaxy and no tool source store.

The report says which tools of a server are open: it is written 0600 and is for administrators only.
"""

from __future__ import annotations

import argparse
import datetime
import logging
import os
import sys
from collections.abc import (
    Iterable,
    Iterator,
)
from concurrent.futures import ProcessPoolExecutor
from fnmatch import fnmatchcase
from typing import (
    Final,
    Literal,
    TYPE_CHECKING,
)

from pydantic import BaseModel

from galaxy.tool_util.parser import get_tool_source
from galaxy.tool_util.patches import (
    BUILTIN,
    ToolPatchCollectionsSummary,
    ToolPatchDatabase,
)
from galaxy.tool_util.security.assessment import (
    ASSESSMENT_FORMAT_VERSION,
    AssessmentSummary,
    EXCLUDED,
    REVIEW_FAILED,
    summarize,
    ToolAssessment,
)
from galaxy.tool_util.security.charsets import (
    at_or_above,
    SEVERITIES,
)
from galaxy.tools.patches import tool_patch_database_from_config
from galaxy.tools.security_assessment import (
    assess_discovered_tool,
    review_mode,
)
from galaxy.tools.source_store.discover import discover_tools
from galaxy.tools.static_findings import (
    refuses_static_findings,
    REVIEW_VERSION,
    reviews_at_load,
)
from galaxy.version import VERSION

if TYPE_CHECKING:
    from galaxy.config import GalaxyAppConfiguration
    from galaxy.tools.source_store.discover import DiscoveredTool

log = logging.getLogger(__name__)

REPORT_FORMAT: Final = "galaxy-tool-security-toolbox-report"
REPORT_FORMAT_VERSION: Final = 1
UNCHECKABLE: Final = "uncheckable"
ADVISORY: Final = "advisory"
ERROR: Final = "error"
FAIL_ON_CHOICES: Final = (*SEVERITIES, UNCHECKABLE, ADVISORY, ERROR)


class ReportConfig(BaseModel):
    """How the configuration reviews tools, and the tool patches it applies."""

    # The review mode of the server: refusing, reporting (report mode) or off.
    mode: Literal["refusing", "reporting", "off"]
    refusing: bool
    reporting: bool
    # The severity the dispositions are of: --severity, else tool_security_refuse_static_findings_severity.
    severity: str
    configured_severity: str
    tool_patches: ToolPatchCollectionsSummary | None = None


class ReportError(BaseModel):
    """A tool file the report could not assess: it is missing or does not parse."""

    path: str
    guid: str | None = None
    error: str


class ToolboxReport(BaseModel):
    format: Literal["galaxy-tool-security-toolbox-report"] = REPORT_FORMAT
    format_version: Literal[1] = REPORT_FORMAT_VERSION
    assessment_format_version: int = ASSESSMENT_FORMAT_VERSION
    generated_at: str
    galaxy_version: str = VERSION
    # The Galaxy version whose analyser made the reviews.
    review_version: str = REVIEW_VERSION
    config: ReportConfig
    # Counts over every tool assessed, listed or not.
    summary: AssessmentSummary
    tools: list[ToolAssessment] = []
    errors: list[ReportError] = []


def outstanding(assessment: ToolAssessment) -> bool:
    """True when the report lists the tool without --include-clean: a finding left, a code, an advisory, or a
    failed review."""
    return bool(
        assessment.severities
        or assessment.codes
        or assessment.advisories_outstanding
        or assessment.status == REVIEW_FAILED
    )


def fails_on(assessment: ToolAssessment, fail_on: Iterable[str]) -> bool:
    """True when a tool meets a --fail-on condition: an outstanding finding at or above a severity, an
    uncheckable code or a failed review (``uncheckable-review-failed``), or an outstanding advisory. A tool the
    reviews leave out meets none."""
    if assessment.status == EXCLUDED:
        return False
    conditions = set(fail_on)
    severities = [s for s in conditions if s in SEVERITIES]
    if any(at_or_above(found, s) for found in assessment.severities.values() for s in severities):
        return True
    uncheckable = bool(assessment.codes) or assessment.status == REVIEW_FAILED
    return (UNCHECKABLE in conditions and uncheckable) or (
        ADVISORY in conditions and bool(assessment.advisories_outstanding)
    )


def load_config(config_file: str) -> GalaxyAppConfiguration:
    """The Galaxy configuration of ``config_file``, as ``galaxy-populate-tool-source-store`` loads it."""
    from galaxy.config import GalaxyAppConfiguration
    from galaxy.util.properties import load_app_properties

    properties = load_app_properties(config_file=config_file, config_section="galaxy")
    return GalaxyAppConfiguration(**properties)


def discovered_tools(config: GalaxyAppConfiguration, *, converters: bool = False) -> list[DiscoveredTool]:
    """Every tool the configuration loads, once per file and guid (the first panel placement wins)."""
    if converters:
        from galaxy.tools.source_store.populator import _ensure_datatypes_registry

        _ensure_datatypes_registry(config)
    seen: set[tuple[str, str | None]] = set()
    found = []
    for tool in discover_tools(config, include_bundled=True, include_converters=converters):
        key = (os.path.realpath(tool.path), tool.guid)
        if key in seen:
            continue
        seen.add(key)
        found.append(tool)
    return found


def _matches(discovered: DiscoveredTool, patterns: list[str]) -> bool:
    """True when the tool's id or guid matches a --tool-id pattern; a tool that does not parse is kept."""
    if not patterns:
        return True
    names = [discovered.guid] if discovered.guid else []
    try:
        tool_id = get_tool_source(discovered.path).parse_id()
    except Exception:
        return True
    names += [tool_id] if tool_id else []
    return any(fnmatchcase(name, pattern) for name in names for pattern in patterns)


Assessed = tuple["DiscoveredTool", ToolAssessment | None, str | None]


def _assess(
    config: GalaxyAppConfiguration,
    db: ToolPatchDatabase | None,
    discovered: DiscoveredTool,
    *,
    detail: bool,
    include_excluded: bool,
    threshold: str,
) -> Assessed:
    try:
        result = assess_discovered_tool(config, db, discovered, detail=detail, threshold=threshold)
        if result.status == EXCLUDED and include_excluded and not detail:
            # Listed with their findings: reviewed only now, since a tool left out is not reviewed otherwise.
            result = assess_discovered_tool(config, db, discovered, detail=True, threshold=threshold)
    except Exception as e:
        return discovered, None, f"{type(e).__name__}: {e}"
    return discovered, result, None


# Each worker process loads the configuration once.
_worker: tuple[GalaxyAppConfiguration, ToolPatchDatabase | None] | None = None


def _init_worker(config_file: str, tool_patch_paths: list[str] | None) -> None:
    global _worker
    logging.basicConfig(level=logging.WARNING)
    config = load_config(config_file)
    if tool_patch_paths is not None:
        config.tool_patch_paths = tool_patch_paths
    _worker = (config, tool_patch_database_from_config(config))


def _assess_in_worker(discovered: DiscoveredTool, detail: bool, include_excluded: bool, threshold: str) -> Assessed:
    assert _worker is not None
    config, db = _worker
    return _assess(config, db, discovered, detail=detail, include_excluded=include_excluded, threshold=threshold)


def _assessments(
    config: GalaxyAppConfiguration,
    tools: list[DiscoveredTool],
    *,
    detail: bool,
    include_excluded: bool,
    threshold: str,
    parallel: int,
    config_file: str | None,
) -> Iterator[Assessed]:
    if parallel <= 1 or config_file is None or len(tools) < 2:
        db = tool_patch_database_from_config(config)
        for tool in tools:
            yield _assess(config, db, tool, detail=detail, include_excluded=include_excluded, threshold=threshold)
        return
    initargs = (config_file, list(config.tool_patch_paths) if config.tool_patch_paths is not None else None)
    with ProcessPoolExecutor(max_workers=parallel, initializer=_init_worker, initargs=initargs) as pool:
        chunksize = max(1, len(tools) // (parallel * 8))
        yield from pool.map(
            _assess_in_worker,
            tools,
            [detail] * len(tools),
            [include_excluded] * len(tools),
            [threshold] * len(tools),
            chunksize=chunksize,
        )


def build_report(
    config: GalaxyAppConfiguration,
    *,
    include_clean: bool = False,
    include_excluded: bool = False,
    detail: bool = False,
    severity: str | None = None,
    tool_ids: Iterable[str] = (),
    converters: bool = False,
    parallel: int = 1,
    config_file: str | None = None,
) -> ToolboxReport:
    """The toolbox report of ``config``: every tool it loads, assessed after its tool patches.

    ``tools`` lists the tools with something outstanding (with ``include_clean``, every tool; with
    ``include_excluded``, also the tools the reviews leave out, with their findings); the summary counts every
    tool. ``parallel`` worker processes, which load ``config_file`` again, share the reviews.
    """
    threshold = severity or config.tool_security_refuse_static_findings_severity
    db = tool_patch_database_from_config(config)
    report = ToolboxReport(
        generated_at=datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        config=ReportConfig(
            mode=review_mode(config),
            refusing=refuses_static_findings(config),
            reporting=reviews_at_load(config),
            severity=threshold,
            configured_severity=config.tool_security_refuse_static_findings_severity,
            tool_patches=db.collections_summary() if db is not None else None,
        ),
        summary=AssessmentSummary(),
    )
    patterns = list(tool_ids)
    tools = [tool for tool in discovered_tools(config, converters=converters) if _matches(tool, patterns)]
    assessed = []
    for discovered, result, error in _assessments(
        config,
        tools,
        detail=detail,
        include_excluded=include_excluded,
        threshold=threshold,
        parallel=parallel,
        config_file=config_file,
    ):
        if result is None:
            report.errors.append(ReportError(path=discovered.path, guid=discovered.guid, error=error or ""))
            continue
        assessed.append(result)
    report.summary = summarize(assessed)
    report.tools = [
        a for a in assessed if (include_excluded if a.status == EXCLUDED else include_clean or outstanding(a))
    ]
    return report


def write_report(report: ToolboxReport, output: str | None) -> None:
    """Print the report, or write it to ``output``, created (or truncated) with mode 0600."""
    text = report.model_dump_json(indent=1) + "\n"
    if output is None or output == "-":
        sys.stdout.write(text)
        return
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="galaxy-tool-security-report",
        description="Write a JSON document of the outstanding static security findings of the tools a Galaxy"
        " configuration loads, after the configured tool patches. It names which tools of the server are open:"
        " keep it private.",
    )
    parser.add_argument("-c", "--config", required=True, help="Galaxy configuration file (galaxy.yml)")
    parser.add_argument("-o", "--output", help="write the report here (mode 0600) instead of to stdout")
    parser.add_argument(
        "--include-clean", action="store_true", help="list every tool, not only those with something outstanding"
    )
    parser.add_argument(
        "--include-excluded",
        action="store_true",
        help="also list the tools the reviews leave out (Galaxy's own, interactive and CWL tools), with their reason"
        " and findings",
    )
    parser.add_argument(
        "--detail", action="store_true", help="add each tool's full review, and its review before its tool patches"
    )
    parser.add_argument(
        "--severity",
        choices=SEVERITIES,
        help="the severity the dispositions are of (default: tool_security_refuse_static_findings_severity)",
    )
    parser.add_argument(
        "--fail-on",
        action="append",
        choices=FAIL_ON_CHOICES,
        default=[],
        help="exit 1 when a tool has an outstanding finding at or above this severity; with"
        f" '{UNCHECKABLE}' when one has an uncheckable code or its review failed; with '{ADVISORY}' when one has"
        f" an outstanding advisory; with '{ERROR}' when a tool file is missing or does not parse (repeatable)",
    )
    parser.add_argument(
        "--tool-id", action="append", default=[], help="only tools whose id or guid matches this glob (repeatable)"
    )
    parser.add_argument(
        "--tool-patch-path",
        action="append",
        dest="tool_patch_paths",
        help="tool patch collection to apply (repeatable, in order); replaces the configuration's tool_patch_paths."
        " A relative directory resolves against the working directory, not config_dir",
    )
    parser.add_argument("--converters", action="store_true", help="also assess the datatype converters")
    parser.add_argument("--parallel", "-j", type=int, default=1, help="worker processes (default 1)")
    parser.add_argument("--verbose", "-v", action="store_true", help="log tool patch and review details")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, stream=sys.stderr)
    config = load_config(args.config)
    if args.tool_patch_paths is not None:
        config.tool_patch_paths = [p if p == BUILTIN else os.path.abspath(p) for p in args.tool_patch_paths]
    report = build_report(
        config,
        include_clean=args.include_clean,
        include_excluded=args.include_excluded,
        detail=args.detail,
        severity=args.severity,
        tool_ids=args.tool_id,
        converters=args.converters,
        parallel=args.parallel,
        config_file=args.config,
    )
    write_report(report, args.output)
    for error in report.errors:
        print(f"galaxy-tool-security-report: {error.path}: {error.error}", file=sys.stderr)
    failed = any(fails_on(a, args.fail_on) for a in report.tools) or (ERROR in args.fail_on and bool(report.errors))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
