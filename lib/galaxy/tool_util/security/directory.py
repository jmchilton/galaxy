"""Review directories of tools on disk: scans, their summaries, and what changed between two scans.

A :class:`ScanDocument` holds one :class:`~.assessment.ToolAssessment` per XML tool found (with its full review)
and an error per path that could not be reviewed. :func:`summarize` counts it; :func:`diff_scans` compares two,
identifying a tool by its id and version and a finding by :func:`~.assessment.finding_identity`. A side can be a
directory, a git revision (``git:<repo>@<rev>[:<subdir>]``), a saved :class:`ScanDocument`, or the JSON of
``galaxy-tool-security-review --json``.

Tool files are parsed as data: macros are expanded, nothing of them is run.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections import Counter
from collections.abc import (
    Iterable,
    Iterator,
)
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import (
    Any,
    Final,
    Literal,
)

from pydantic import BaseModel

from galaxy.tool_util.loader_directory import (
    find_possible_tools_from_path,
    looks_like_a_tool_xml,
)
from galaxy.tool_util.parser import get_tool_source
from galaxy.tool_util.parser.interface import ToolSource
from galaxy.tool_util.parser.xml import XmlToolSource
from galaxy.tool_util.patches import (
    load_tool_patch_database,
    PatchState,
    ToolPatchDatabase,
)
from galaxy.tool_util.patches.model import REPRODUCIBILITY_LEVELS
from galaxy.version import VERSION
from . import review_tool_source
from .assessment import (
    assessment,
    AssessmentSummary,
    failed_assessment,
    finding_identity,
    FindingIdentity,
    FindingModel,
    REVIEW_FAILED,
    review_severities,
    reviewed_assessment,
    ReviewModel,
    summarize as summarize_assessments,
    tool_identity,
    ToolAssessment,
    ToolIdentity,
    UncheckableModel,
)
from .charsets import (
    at_or_above,
    HIGH,
    SEVERITIES,
)
from .patch_review import (
    PatchReview,
    review_patches,
)
from .refusal import StaticReview
from .report import Report
from .vcs import (
    git_archive,
    git_resolve,
)

NOT_XML: Final = "not reviewed: only XML tools are analysed"
NO_TOOLS: Final = "no tools found"
MACROS_OUTSIDE: Final = "not reviewed: it imports macros from outside the archived tree"
# The key of the summary in the review CLI's --json; a tool path never starts with it.
SUMMARY_KEY: Final = "__summary__"
SCAN_FORMAT: Final = "galaxy-tool-security-scan"
DIFF_FORMAT: Final = "galaxy-tool-security-diff"
SCAN_FORMAT_VERSION: Final = 1
DIFF_FORMAT_VERSION: Final = 1
GIT_PREFIX: Final = "git:"
# How many of the worst tools a summary names.
WORST_TOOLS: Final = 20


# --- walking paths for tools (shared with ``galaxy-tool-security-review``) ---


@dataclass(frozen=True)
class Reviewed:
    # The patched tool and its report when patch_review is set.
    tool_source: ToolSource
    report: Report
    patch_review: PatchReview | None = None


@dataclass(frozen=True)
class NotReviewed:
    error: str
    # The tool, when it loaded but its review raised, and what the review raised.
    tool_source: ToolSource | None = None
    exception: BaseException | None = None


def describe_error(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}"


def identify(tool_source: ToolSource | None) -> tuple[str | None, str | None]:
    """The id and version of a tool, or Nones when it has none or they cannot be read."""
    if tool_source is None:
        return None, None
    try:
        return tool_source.parse_id(), tool_source.parse_version()
    except Exception:
        return None, None


def directory_tool_files(directory: str) -> list[tuple[str, bool]]:
    """The tool files under the directory, shown under it, and whether each is XML; others are not loaded."""
    root = os.path.abspath(directory)
    found = find_possible_tools_from_path(directory, recursive=True, enable_beta_formats=True)
    return sorted((os.path.join(directory, os.path.relpath(path, root)), looks_like_a_tool_xml(path)) for path in found)


def macros_outside(tool_source: ToolSource, root: str) -> list[str]:
    """The macro files ``tool_source`` imported from outside the directory ``root``."""
    real = os.path.realpath(root)
    paths = getattr(tool_source, "macro_paths", None) or []
    return [p for p in paths if os.path.commonpath([real, os.path.realpath(p)]) != real]


def tool_sources(paths: Iterable[str], contain: str | None = None) -> Iterator[tuple[str, ToolSource | str]]:
    """Each XML tool of the paths once, under the first path that reaches it, or why a path is not reviewed.

    With ``contain`` (an archived tree), a tool that imports macros from outside that directory is not reviewed.
    """
    seen: set[str] = set()
    for path in paths:
        found = directory_tool_files(path) if os.path.isdir(path) else [(path, True)]
        if not found:
            yield path, NO_TOOLS
        for shown, xml in found:
            real = os.path.realpath(shown)
            if real in seen:
                continue
            seen.add(real)
            if not xml:
                yield shown, NOT_XML
                continue
            try:
                tool_source = get_tool_source(shown)
            except Exception as e:
                yield shown, describe_error(e)
                continue
            if not isinstance(tool_source, XmlToolSource):
                yield shown, NOT_XML
            elif contain is not None and macros_outside(tool_source, contain):
                yield shown, MACROS_OUTSIDE
            else:
                yield shown, tool_source


def reviews(
    paths: Iterable[str],
    patch_db: ToolPatchDatabase | None = None,
    guid: str | None = None,
    contain: str | None = None,
) -> Iterator[tuple[str, Reviewed | NotReviewed]]:
    """The review of each tool of the paths, before and after its tool patches when ``patch_db`` is given."""
    for path, found in tool_sources(paths, contain):
        if isinstance(found, str):
            yield path, NotReviewed(found)
            continue
        try:
            if patch_db is None:
                reviewed = Reviewed(found, review_tool_source(found))
            else:
                review = review_patches(found, patch_db, guid=guid)
                reviewed = Reviewed(review.patched, review.after, review)
        except Exception as e:
            yield path, NotReviewed(describe_error(e), found, e)
        else:
            yield path, reviewed


def offline_patch_database(paths: Iterable[str]) -> ToolPatchDatabase:
    """The tool patch collections at ``paths``, in order, with every op applied whatever a site's policy or
    release series would allow, as offline reviews apply them. Raises ValueError when a path is not loadable."""
    paths = list(paths)
    db = load_tool_patch_database(paths, reproducibility=REPRODUCIBILITY_LEVELS[-1], requirement_changes=True)
    if len(db.collections) != len(paths):
        raise ValueError("a --tool-patch-path is not a loadable tool patch collection (see the log)")
    return db


# --- scans ---


class ScannedTool(BaseModel):
    # The tool file, relative to the scanned directory when it is under one.
    path: str
    assessment: ToolAssessment


class ScanError(BaseModel):
    path: str
    error: str
    tool_id: str | None = None
    version: str | None = None


class ScanDocument(BaseModel):
    """The review of every tool of some paths, with the review of each in full."""

    format: Literal["galaxy-tool-security-scan"] = SCAN_FORMAT
    format_version: Literal[1] = SCAN_FORMAT_VERSION
    review_version: str = VERSION
    # What was scanned: the paths, a git revision, or the file a scan was read from.
    source: str | None = None
    tools: list[ScannedTool] = []
    errors: list[ScanError] = []


def _relative(path: str, roots: list[str]) -> str:
    absolute = os.path.abspath(path)
    for root in roots:
        if os.path.isdir(root):
            root = os.path.abspath(root)
            if os.path.commonpath([root, absolute]) == root:
                return os.path.relpath(absolute, root)
    return os.path.basename(path) if os.path.isabs(path) else path


def assess_reviewed(
    path: str, reviewed: Reviewed, *, threshold: str = HIGH, shown: str | None = None
) -> ToolAssessment:
    """The assessment of a tool reviewed by :func:`reviews`, with both reviews in full; ``shown`` is its path."""
    return reviewed_assessment(
        tool_identity(reviewed.tool_source, tool_path=shown or path),
        reviewed.report,
        patch=reviewed.tool_source.patch_state,
        patch_review=reviewed.patch_review,
        threshold=threshold,
    )


def scanned(
    path: str, result: Reviewed | NotReviewed, *, rel: str | None = None, threshold: str = HIGH
) -> ScannedTool | ScanError:
    """A tool of a scan: assessed when it was reviewed or its review raised (``review_failed``), else an error."""
    rel = rel or path
    if isinstance(result, Reviewed):
        return ScannedTool(path=rel, assessment=assess_reviewed(path, result, threshold=threshold, shown=rel))
    tool_id, version = identify(result.tool_source)
    if result.tool_source is None or result.exception is None or tool_id is None:
        return ScanError(path=rel, error=result.error, tool_id=tool_id, version=version)
    identity = tool_identity(result.tool_source, tool_path=rel)
    return ScannedTool(path=rel, assessment=failed_assessment(identity, result.exception))


def scan_paths(
    paths: Iterable[str],
    *,
    patch_db: ToolPatchDatabase | None = None,
    guid: str | None = None,
    threshold: str = HIGH,
    source: str | None = None,
    contain: str | None = None,
) -> ScanDocument:
    """Review every XML tool of ``paths`` (files, or directories searched recursively) after ``patch_db``'s patches.

    Each tool is reviewed once, under the first path that reaches it. A tool whose review raised is listed as
    ``review_failed``; a path that is not an XML tool, does not parse or holds no tool is an error. Tool paths are
    relative to the directory they were found in. With ``contain``, a tool importing macros from outside that
    directory is an error.
    """
    paths = list(paths)
    scan = ScanDocument(source=source or " ".join(paths))
    for path, result in reviews(paths, patch_db, guid, contain):
        entry = scanned(path, result, rel=_relative(path, paths), threshold=threshold)
        if isinstance(entry, ScanError):
            scan.errors.append(entry)
        else:
            scan.tools.append(entry)
    return scan


def parse_git_side(spec: str) -> tuple[str, str, str | None]:
    """``git:<repo>@<rev>[:<subdir>]`` as ``(repo, rev, subdir)``."""
    match = re.fullmatch(r"git:(?P<repo>.+?)@(?P<rev>[^:@]+)(?::(?P<subdir>.*))?", spec)
    if not match:
        raise ValueError(f"{spec!r} is not git:<repo path>@<rev>[:<subdir>]")
    return match["repo"], match["rev"], match["subdir"] or None


def scan_git_revision(
    repo: str,
    rev: str,
    subdir: str | None = None,
    *,
    patch_db: ToolPatchDatabase | None = None,
    threshold: str = HIGH,
) -> ScanDocument:
    """Scan ``subdir`` of the git repository ``repo`` at ``rev``, archived into a private temporary directory.

    git runs without system or global configuration. The archive is removed afterwards; tool paths in the scan
    are relative to ``subdir``.
    """
    node = git_resolve(repo, rev)
    tmp = tempfile.mkdtemp(prefix="galaxy-tool-security-")
    try:
        tree = os.path.join(tmp, "tree")
        root = git_archive(repo, node, tree, subdir)
        scan = scan_paths([root], patch_db=patch_db, threshold=threshold, contain=tree)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    scan.source = f"{GIT_PREFIX}{repo}@{node}" + (f":{subdir}" if subdir else "")
    return scan


def load_scan(side: str, *, patch_db: ToolPatchDatabase | None = None, threshold: str = HIGH) -> ScanDocument:
    """One side of a diff: a directory or tool file (scanned now), a git revision, or a JSON scan or review file."""
    if side.startswith(GIT_PREFIX):
        repo, rev, subdir = parse_git_side(side)
        return scan_git_revision(repo, rev, subdir, patch_db=patch_db, threshold=threshold)
    if os.path.isdir(side) or not side.endswith(".json"):
        return scan_paths([side], patch_db=patch_db, threshold=threshold)
    with open(side) as fh:
        document = json.load(fh)
    if isinstance(document, dict) and document.get("format") == SCAN_FORMAT:
        return ScanDocument.model_validate(document)
    return scan_from_review_json(document, source=side, threshold=threshold)


def scan_from_review_json(document: Any, *, source: str | None = None, threshold: str = HIGH) -> ScanDocument:
    """A scan of the JSON ``galaxy-tool-security-review --json`` prints (``{path: report}``)."""
    if not isinstance(document, dict):
        raise ValueError("not a scan or review JSON document")
    scan = ScanDocument(source=source)
    paths = [path for path in document if path != SUMMARY_KEY]
    for path in paths:
        entry = document[path]
        tool_id, version = entry.get("tool_id"), entry.get("tool_version")
        if "error" in entry:
            scan.errors.append(ScanError(path=path, error=entry["error"], tool_id=tool_id, version=version))
            continue
        scan.tools.append(ScannedTool(path=path, assessment=_assessment_of_report(entry, path, threshold)))
    return scan


def _finding_of_dict(finding: dict[str, Any]) -> FindingModel:
    refs = finding.get("refs") or []
    return FindingModel.model_validate(
        {
            **{k: v for k, v in finding.items() if k in FindingModel.model_fields and k != "refs"},
            "params": sorted({ref["param"] for ref in refs if ref.get("param")}),
            "refs": sorted(refs, key=lambda r: (r.get("accessor"), r.get("param") or "", r.get("key") or "")),
        }
    )


def _review_of_dict(entry: dict[str, Any]) -> ReviewModel:
    return ReviewModel(
        tool_id=entry.get("tool_id"),
        max_severity=entry.get("max_severity"),
        findings=[_finding_of_dict(f) for f in entry.get("findings", [])],
        codes=[UncheckableModel(code=code, reason="") for code in entry.get("codes", [])],
        uncheckable_locations=entry.get("uncheckable_locations", {}),
        unanalyzed=entry.get("unanalyzed", []),
    )


def _assessment_of_report(entry: dict[str, Any], path: str, threshold: str) -> ToolAssessment:
    review = _review_of_dict(entry)
    severities = review_severities(review)
    stored = StaticReview(severities=severities, codes=entry.get("codes", []), version="")
    identity = ToolIdentity(tool_id=entry.get("tool_id") or "", version=entry.get("tool_version"), config_file=path)
    result = assessment(identity, patch=None, review=stored, threshold=threshold)
    # The review JSON does not say which Galaxy made it.
    result.review_version = None
    result.patches = [PatchState.model_validate(state) for state in entry.get("patches") or []]
    result.review = review
    return result


# --- summaries ---


class WorstTool(BaseModel):
    path: str
    tool_id: str
    version: str | None = None
    max_severity: str | None = None
    findings: int = 0
    codes: list[str] = []


class ScanSummary(BaseModel):
    """Counts over a scan: findings by rule and severity, tools by code, patch state and disposition."""

    tools: int = 0
    errors: int = 0
    # rule -> severity -> number of findings.
    by_rule: dict[str, dict[str, int]] = {}
    by_severity: dict[str, int] = {}
    # Numbers of tools.
    by_code: dict[str, int] = {}
    by_patch_state: dict[str, int] = {}
    assessments: AssessmentSummary = AssessmentSummary()
    worst: list[WorstTool] = []


def _findings(a: ToolAssessment) -> list[FindingModel]:
    return a.review.findings if a.review else []


def summarize(scan: ScanDocument, *, worst: int = WORST_TOOLS) -> ScanSummary:
    """Count a scan's findings by rule and severity, its tools by code, patch state and disposition, and name the
    ``worst`` tools: those with the worst severity, then the most findings."""
    by_rule: dict[str, Counter[str]] = {}
    by_severity: Counter[str] = Counter()
    by_code: Counter[str] = Counter()
    by_patch_state: Counter[str] = Counter()
    for tool in scan.tools:
        for finding in _findings(tool.assessment):
            by_rule.setdefault(finding.rule, Counter())[finding.severity] += 1
            by_severity[finding.severity] += 1
        by_code.update(set(tool.assessment.codes))
        by_patch_state.update({state.state for state in tool.assessment.patches})

    def rank(tool: ScannedTool) -> tuple[int, int, str]:
        a = tool.assessment
        level = SEVERITIES.index(a.max_severity) if a.max_severity else -1
        return (-level, -len(_findings(a)), tool.path)

    ranked = sorted((t for t in scan.tools if t.assessment.max_severity), key=rank)[:worst]
    return ScanSummary(
        tools=len(scan.tools),
        errors=len(scan.errors),
        by_rule={rule: _by_severity(counts) for rule, counts in sorted(by_rule.items())},
        by_severity=_by_severity(by_severity),
        by_code=dict(sorted(by_code.items())),
        by_patch_state=dict(sorted(by_patch_state.items())),
        assessments=summarize_assessments(t.assessment for t in scan.tools),
        worst=[
            WorstTool(
                path=t.path,
                tool_id=t.assessment.tool_id,
                version=t.assessment.version,
                max_severity=t.assessment.max_severity,
                findings=len(_findings(t.assessment)),
                codes=t.assessment.codes,
            )
            for t in ranked
        ],
    )


def _by_severity(counts: Counter[str]) -> dict[str, int]:
    """Counts by severity, worst first, without zeros."""
    return {severity: counts[severity] for severity in reversed(SEVERITIES) if counts[severity]}


# --- diffs ---

# ``unreviewable``: reviewed before, but on the after side its review raised or its file did not parse or load.
DiffStatus = Literal["added", "removed", "changed", "unchanged", "unreviewable"]


class ChangedFinding(BaseModel):
    """A finding on both sides whose severity changed."""

    before: FindingModel
    after: FindingModel


class ToolDiff(BaseModel):
    tool_id: str
    version: str | None = None
    # The tool file on each side, relative to its root.
    before_path: str | None = None
    after_path: str | None = None
    status: DiffStatus
    introduced: list[FindingModel] = []
    cleared: list[FindingModel] = []
    changed: list[ChangedFinding] = []
    codes_added: list[str] = []
    codes_removed: list[str] = []


class DiffTotals(BaseModel):
    tools_added: int = 0
    tools_removed: int = 0
    tools_changed: int = 0
    tools_unreviewable: int = 0
    introduced: int = 0
    cleared: int = 0
    changed: int = 0
    codes_added: int = 0
    codes_removed: int = 0


class ScanDiff(BaseModel):
    """What changed between two scans, per tool id and version; unchanged tools are left out."""

    format: Literal["galaxy-tool-security-diff"] = DIFF_FORMAT
    format_version: Literal[1] = DIFF_FORMAT_VERSION
    review_version: str = VERSION
    before: str | None = None
    after: str | None = None
    tools: list[ToolDiff] = []
    totals: DiffTotals = DiffTotals()
    errors_before: list[ScanError] = []
    errors_after: list[ScanError] = []


ToolKey = tuple[str, str | None, str]


def _keyed(scan: ScanDocument) -> dict[ToolKey, ScannedTool]:
    """Tools by id and version; when an id and version appear twice, the relative path tells them apart."""
    counts = Counter((t.assessment.tool_id, t.assessment.version) for t in scan.tools)
    keyed = {}
    for tool in scan.tools:
        ident = (tool.assessment.tool_id, tool.assessment.version)
        keyed[(*ident, tool.path if counts[ident] > 1 else "")] = tool
    return keyed


def _match_unique(before: dict[ToolKey, ScannedTool], after: dict[ToolKey, ScannedTool]) -> None:
    """A tool id and version unique on one side and repeated on the other is matched to its same path there."""
    for one, other in ((before, after), (after, before)):
        for key in [k for k in one if k[2] == ""]:
            twins = [k for k in other if k[:2] == key[:2] and k[2]]
            if twins and (same := next((k for k in twins if k[2] == one[key].path), None)):
                one[same] = one.pop(key)


def _selected(finding: FindingModel, rules: set[str] | None) -> bool:
    return rules is None or finding.rule in rules


def _diff_tool(before: ScannedTool | None, after: ScannedTool | None, rules: set[str] | None) -> ToolDiff:
    some = after or before
    assert some is not None
    result = ToolDiff(
        tool_id=some.assessment.tool_id,
        version=some.assessment.version,
        before_path=before.path if before else None,
        after_path=after.path if after else None,
        status="added" if before is None else "removed" if after is None else "unchanged",
    )
    old = [f for f in _findings(before.assessment) if _selected(f, rules)] if before else []
    new = [f for f in _findings(after.assessment) if _selected(f, rules)] if after else []
    old_by: dict[FindingIdentity, list[FindingModel]] = {}
    for finding in old:
        old_by.setdefault(finding_identity(finding), []).append(finding)
    new_ids = {finding_identity(f) for f in new}
    for finding in new:
        matches = old_by.get(finding_identity(finding))
        if not matches:
            result.introduced.append(finding)
        elif finding.severity not in {m.severity for m in matches}:
            closest = max(matches, key=lambda m: SEVERITIES.index(m.severity))
            result.changed.append(ChangedFinding(before=closest, after=finding))
    result.cleared = [f for f in old if finding_identity(f) not in new_ids]
    old_codes = set(before.assessment.codes) if before else set()
    new_codes = set(after.assessment.codes) if after else set()
    result.codes_added = sorted(new_codes - old_codes)
    result.codes_removed = sorted(old_codes - new_codes)
    if result.status == "unchanged" and (
        result.introduced or result.cleared or result.changed or result.codes_added or result.codes_removed
    ):
        result.status = "changed"
    return result


def diff_scans(
    before: ScanDocument,
    after: ScanDocument,
    *,
    rules: Iterable[str] | None = None,
    tool_ids: Iterable[str] | None = None,
) -> ScanDiff:
    """What ``after`` changed against ``before``: tools added and removed, findings introduced, cleared and changed
    in severity, and uncheckable codes added and removed.

    A finding is the same on both sides when :func:`~.assessment.finding_identity` says so: a finding that moved
    to another line is unchanged, one that now reads another input is cleared there and introduced here. A
    finding whose severity only went down is ``changed``, not cleared. ``rules`` and ``tool_ids`` (glob patterns)
    narrow the comparison.
    """
    rule_set = set(rules) if rules else None
    patterns = list(tool_ids or [])
    old, new = _keyed(before), _keyed(after)
    _match_unique(old, new)
    diff = ScanDiff(before=before.source, after=after.source, errors_before=before.errors, errors_after=after.errors)
    for key in sorted(set(old) | set(new), key=lambda k: (k[0], k[1] or "", k[2])):
        if patterns and not any(fnmatchcase(key[0], p) for p in patterns):
            continue
        was, now = old.get(key), new.get(key)
        if was is not None and _unreviewable(was, now, after.errors):
            tool = ToolDiff(
                tool_id=was.assessment.tool_id,
                version=was.assessment.version,
                before_path=was.path,
                after_path=now.path if now else None,
                status="unreviewable",
            )
        else:
            tool = _diff_tool(was, now, rule_set)
        if tool.status == "unchanged":
            continue
        diff.tools.append(tool)
    totals = diff.totals
    for tool in diff.tools:
        totals.tools_added += tool.status == "added"
        totals.tools_removed += tool.status == "removed"
        totals.tools_changed += tool.status == "changed"
        totals.tools_unreviewable += tool.status == "unreviewable"
        totals.introduced += len(tool.introduced)
        totals.cleared += len(tool.cleared)
        totals.changed += len(tool.changed)
        totals.codes_added += len(tool.codes_added)
        totals.codes_removed += len(tool.codes_removed)
    return diff


def _unreviewable(before: ScannedTool, after: ScannedTool | None, errors: list[ScanError]) -> bool:
    """True when a tool reviewed before cannot be told about after: its review raised, or its file is an error."""
    if before.assessment.status == REVIEW_FAILED:
        return False
    if after is not None:
        return after.assessment.status == REVIEW_FAILED
    ident = (before.assessment.tool_id, before.assessment.version)
    return any(e.path == before.path or (e.tool_id, e.version) == ident for e in errors)


def new_errors(diff: ScanDiff) -> list[ScanError]:
    """The errors of the after side at paths that had none before."""
    old = {e.path for e in diff.errors_before}
    return [e for e in diff.errors_after if e.path not in old]


def gate_failures(diff: ScanDiff, severity: str) -> list[str]:
    """Why a diff fails a gate at ``severity``: new or worsened findings at or above it, tools that cannot be
    reviewed any more, and new errors. A change that stops a tool from being reviewed never passes."""
    reasons = [
        f"{tool.tool_id} {tool.version or ''}: {f.severity} {f.rule} is new or worse"
        for tool, f in introduced_at_or_above(diff, severity)
    ]
    reasons += [
        f"{t.tool_id} {t.version or ''}: no longer reviewable" for t in diff.tools if t.status == "unreviewable"
    ]
    reasons += [f"{e.path}: {e.error}" for e in new_errors(diff)]
    return reasons


def introduced_at_or_above(diff: ScanDiff, severity: str) -> list[tuple[ToolDiff, FindingModel]]:
    """The introduced findings, and those whose severity went up, at or above ``severity``."""
    found = []
    for tool in diff.tools:
        found += [(tool, f) for f in tool.introduced if at_or_above(f.severity, severity)]
        found += [
            (tool, c.after)
            for c in tool.changed
            if at_or_above(c.after.severity, severity)
            and SEVERITIES.index(c.after.severity) > SEVERITIES.index(c.before.severity)
        ]
    return found


__all__ = (
    "assess_reviewed",
    "diff_scans",
    "DiffTotals",
    "gate_failures",
    "introduced_at_or_above",
    "new_errors",
    "scanned",
    "SUMMARY_KEY",
    "load_scan",
    "NO_TOOLS",
    "NOT_XML",
    "NotReviewed",
    "offline_patch_database",
    "Reviewed",
    "reviews",
    "scan_from_review_json",
    "scan_git_revision",
    "scan_paths",
    "ScanDiff",
    "ScanDocument",
    "ScanError",
    "ScannedTool",
    "ScanSummary",
    "summarize",
    "tool_sources",
    "ToolDiff",
    "WorstTool",
)
