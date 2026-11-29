"""The tool security admin API: tool patch states and static review findings of the loaded tools.

Admins only: outstanding findings and advisories tell an attacker which tools of a server are open. The models
live here rather than in :mod:`galaxy.schema`, which cannot depend on galaxy-tool-util.
"""

import logging
import os
from typing import (
    Literal,
)

from pydantic import BaseModel

from galaxy import exceptions
from galaxy.structured_app import StructuredApp
from galaxy.tool_util.patches import (
    PatchCollection,
    PatchPolicy,
    ToolPatchDatabase,
)
from galaxy.tool_util.patches.model import (
    Advisory,
    PatchFile,
    PatchOp,
    UpstreamRef,
)
from galaxy.tool_util.security.assessment import (
    ASSESSMENT_FORMAT_VERSION,
    AssessmentSummary,
    code_catalog,
    CodeDescription,
    Disposition,
    FindingKind,
    ReviewStatus,
    rule_catalog,
    rule_kind,
    RuleDescription,
    summarize,
    ToolAssessment,
)
from galaxy.tool_util.security.charsets import (
    at_or_above,
    SEVERITIES,
)
from galaxy.tools.security_assessment import (
    assess_loaded_tool,
    iter_loaded_tools,
    review_mode,
    ReviewMode,
)
from galaxy.tools.static_findings import REVIEW_VERSION

log = logging.getLogger(__name__)

PatchedFilter = Literal["any", "applied", "mismatch", "none"]
Severity = Literal["critical", "high", "medium", "low", "info"]


class ToolSecurityListQuery(BaseModel):
    """Filters of the tool list; rule filters (``disposition``, ``kind``, ``min_severity``) match one rule."""

    status: ReviewStatus | None = None
    disposition: Disposition | None = None
    kind: FindingKind | None = None
    min_severity: Severity | None = None
    patched: PatchedFilter | None = None
    has_codes: bool | None = None
    advisories: bool | None = None
    # A substring of the tool's id or name, in any case.
    q: str | None = None


class ToolPatchCollectionView(BaseModel):
    name: str
    version: str
    digest: str
    path: str
    # Patch files in the collection, and those a loaded tool matched (the only ones the API serves).
    patch_files: int
    matched_files: int


class ToolPatchesOverview(BaseModel):
    collections: list[ToolPatchCollectionView]
    policy: PatchPolicy
    galaxy_series: str | None = None
    # Patch states this process reported when it patched tool sources; a cached toolbox parses only changed tools.
    process_state_counts: dict[str, int]


class ToolSecurityOverview(BaseModel):
    mode: ReviewMode
    # The lowest severity that refuses (refusing) or would refuse (reporting, off).
    severity: str
    review_version: str
    # The version of the ToolAssessment format the tool endpoints return.
    assessment_format_version: int
    tool_patches: ToolPatchesOverview | None = None
    # Counts over every loaded tool; None when not asked for.
    summary: AssessmentSummary | None = None
    rules: list[RuleDescription]
    codes: list[CodeDescription]
    # Every severity, most severe first.
    severities: list[str]


class PatchOpView(BaseModel):
    op: Literal["replace_text", "replace_element", "add_element", "remove_element"]
    kind: str
    needed_from: str | None = None
    # The path the op selects, or the parent element add_element adds to.
    selector: str
    old: str | None = None
    new: str | None = None
    position: str | None = None
    occurrences: int


class ToolPatchFileView(BaseModel):
    collection: str
    collection_version: str
    path: str
    sha256: str | None = None
    raw: str
    # Set when the file does not parse or validate; the parsed fields are then empty.
    error: str | None = None
    kind: str | None = None
    upstream: list[UpstreamRef] = []
    needed_from: str | None = None
    collection_fix: bool = False
    # A security advisory for review findings with no upstream fix.
    review_finding: bool = False
    reproducibility: str | None = None
    reproducibility_doc: str | None = None
    reproducibility_reason: str | None = None
    changes_requirements: bool = False
    advisory: Advisory | None = None
    ops: list[PatchOpView] = []
    # The loaded tool versions whose patch states name this file.
    tools: list[str] = []


def _op_view(patch: PatchFile, op: PatchOp) -> PatchOpView:
    body = op.body
    name = next(
        name for name in ("replace_text", "replace_element", "add_element", "remove_element") if getattr(op, name)
    )
    return PatchOpView(
        op=name,
        kind=patch.op_kind(op),
        needed_from=op.needed_from,
        selector=body.selector,
        old=getattr(body, "old", None),
        new=getattr(body, "new", None),
        position=getattr(body, "position", None),
        occurrences=body.occurrences,
    )


def _matches(assessment: ToolAssessment, query: ToolSecurityListQuery) -> bool:
    if query.status is not None and assessment.status != query.status:
        return False
    if query.q and not any(query.q.lower() in (text or "").lower() for text in (assessment.tool_id, assessment.name)):
        return False
    states = {state.state for state in assessment.patches}
    if query.patched == "any" and not states:
        return False
    if query.patched == "none" and states:
        return False
    if query.patched in ("applied", "mismatch") and query.patched not in states:
        return False
    if query.has_codes is not None and bool(assessment.codes) != query.has_codes:
        return False
    if query.advisories is not None and bool(assessment.advisories_outstanding) != query.advisories:
        return False
    if query.disposition is None and query.kind is None and query.min_severity is None:
        return True
    return any(
        (query.disposition is None or assessment.dispositions.get(rule) == query.disposition)
        and (query.kind is None or rule_kind(rule) == query.kind)
        and (query.min_severity is None or at_or_above(severity, query.min_severity))
        for rule, severity in assessment.severities.items()
    )


class ToolSecurityService:
    """Maps the toolbox, its tool patches and the review config into the tool security admin models."""

    def __init__(self, app: StructuredApp) -> None:
        self.app = app

    def _assessments(self) -> list[ToolAssessment]:
        toolbox, config = self.app.toolbox, self.app.config
        return [assess_loaded_tool(toolbox, tool, config) for tool in iter_loaded_tools(toolbox)]

    def overview(self, summary: bool = True) -> ToolSecurityOverview:
        """The mode, collections and catalogs; ``summary`` adds counts, a pass over every loaded tool."""
        config = self.app.config
        assessments = self._assessments() if summary else None
        return ToolSecurityOverview(
            mode=review_mode(config),
            severity=config.tool_security_refuse_static_findings_severity,
            review_version=REVIEW_VERSION,
            assessment_format_version=ASSESSMENT_FORMAT_VERSION,
            tool_patches=self._tool_patches(self.app.tool_patches),
            summary=summarize(assessments) if assessments is not None else None,
            rules=rule_catalog(),
            codes=code_catalog(),
            severities=list(reversed(SEVERITIES)),
        )

    def _tool_patches(self, db: ToolPatchDatabase | None) -> ToolPatchesOverview | None:
        if db is None:
            return None
        matched = self._matched_files()
        summary = db.collections_summary()
        return ToolPatchesOverview(
            collections=[
                ToolPatchCollectionView(
                    name=c.name,
                    version=c.version,
                    digest=c.digest,
                    path=c.root,
                    patch_files=len(c.paths()),
                    matched_files=len({path for name, path in matched if name == c.name}),
                )
                for c in db.collections
            ],
            policy=summary.policy,
            galaxy_series=summary.galaxy_series,
            process_state_counts=dict(sorted(db.state_counts().items())),
        )

    def _matched_files(self) -> dict[tuple[str, str], list[str]]:
        """The (collection, path) of each patch file a loaded tool's patch state names, with those tools."""
        matched: dict[tuple[str, str], list[str]] = {}
        for tool in iter_loaded_tools(self.app.toolbox):
            for state in tool.patch.states if tool.patch else []:
                tools = matched.setdefault((state.collection.name, state.path), [])
                label = f"{tool.id} {tool.version}" if tool.version else str(tool.id)
                if label not in tools:
                    tools.append(label)
        return matched

    def tools(self, query: ToolSecurityListQuery) -> list[ToolAssessment]:
        return [a for a in self._assessments() if _matches(a, query)]

    def tool(self, tool_id: str, tool_version: str | None = None) -> ToolAssessment:
        toolbox = self.app.toolbox
        # get_tool falls back to the newest version: a version asked for must match.
        tool = toolbox.get_tool(tool_id, tool_version=tool_version)
        if tool is None or (tool_version is not None and tool.version != tool_version):
            version = f" version {tool_version}" if tool_version else ""
            raise exceptions.ObjectNotFound(f"No tool {tool_id}{version} is loaded.")
        return assess_loaded_tool(toolbox, tool, self.app.config, detail=True)

    def patch_file(self, collection: str, path: str) -> ToolPatchFileView:
        """One patch file a loaded tool matched; any other path is not found, so nothing else is read."""
        db = self.app.tool_patches
        not_found = exceptions.ObjectNotFound(f"No tool patch file {path} of collection {collection} matched a tool.")
        if db is None:
            raise not_found
        matched = self._matched_files().get((collection, path))
        found = [c for c in db.collections if c.name == collection and path in c.paths()]
        if not matched or not found:
            raise not_found
        return self._file_view(found[0], path, matched)

    @staticmethod
    def _file_view(c: PatchCollection, rel: str, tools: list[str]) -> ToolPatchFileView:
        file_path = os.path.realpath(os.path.join(c.root, rel))
        if os.path.commonpath([file_path, c.root]) != c.root:
            raise exceptions.ObjectNotFound(f"No tool patch file {rel} of collection {c.name} matched a tool.")
        with open(file_path, encoding="utf-8", errors="replace") as f:
            raw = f.read()
        view = ToolPatchFileView(
            collection=c.name, collection_version=c.version, path=rel, sha256=c.file_sha256(rel), raw=raw, tools=tools
        )
        loaded = c.load(rel)
        if loaded is None:
            view.error = "The file does not parse or validate as a tool patch file: Galaxy skips it (see the log)."
            return view
        patch = loaded.patch
        view.kind = patch.kind
        view.upstream = patch.upstream
        view.needed_from = patch.needed_from
        view.collection_fix = bool(patch.collection_fix)
        view.review_finding = bool(patch.review_finding)
        view.reproducibility = patch.reproducibility
        view.reproducibility_doc = patch.reproducibility_doc
        view.reproducibility_reason = patch.reproducibility_reason
        view.changes_requirements = patch.changes_requirements
        view.advisory = patch.advisory
        view.ops = [_op_view(patch, op) for op in patch.ops or []]
        return view
