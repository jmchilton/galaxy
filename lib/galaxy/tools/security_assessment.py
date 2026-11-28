"""Assess the tools Galaxy loaded: their patch states and stored static reviews, and a full review on request.

Listing reads what each loaded tool already holds (``Tool.patch``, ``Tool.static_review``, or the index entry
of a cached tool) and never runs the analyser or materializes a cached tool. A detail assessment materializes
one tool, reviews the source it runs (already patched) and, when a patch applied, the unpatched file on disk.
"""

import logging
import os
from collections.abc import Iterator
from typing import (
    Literal,
    TYPE_CHECKING,
    Union,
)

from galaxy.tool_util.parser import get_tool_source
from galaxy.tool_util.parser.interface import ToolSource
from galaxy.tool_util.patches import (
    ToolPatchDatabase,
    ToolPatchInfo,
)
from galaxy.tool_util.security import review_tool_source
from galaxy.tool_util.security.assessment import (
    assess_tool_source,
    assessment,
    NOT_REVIEWED,
    outstanding_rules,
    patch_review_model,
    patched,
    PatchReviewModel,
    review_model,
    ToolAssessment,
    ToolIdentity,
    ToolShedRepositoryRef,
    worst_severity,
)
from galaxy.tool_util.security.patch_review import PatchReview
from galaxy.tool_util.security.refusal import StaticReview
from galaxy.tool_util.security.report import Report
from galaxy.tools.patches import apply_tool_patches
from galaxy.tools.security_refusal import (
    built_tool_type,
    review_exclusion,
)
from galaxy.tools.static_findings import (
    refuses_static_findings,
    REVIEW_VERSION,
    reviews_at_load,
)
from galaxy.util.path import StrPath

if TYPE_CHECKING:
    from galaxy.config import GalaxyAppConfiguration
    from galaxy.tool_util.toolbox.base import AbstractToolBox
    from galaxy.tools import Tool
    from galaxy.tools.cached_toolbox import CachedTool
    from galaxy.tools.source_store.discover import DiscoveredTool

log = logging.getLogger(__name__)

LoadedTool = Union["Tool", "CachedTool"]
ReviewMode = Literal["refusing", "reporting", "off"]

# Dynamic tools are created from the database, not loaded from a file: the review at load never sees them.
DYNAMIC_TOOL = "it is a dynamic tool"
NOT_REVIEWED_AT_LOAD = (
    "Tools are not reviewed when they load on this server: these findings are from a review run now and refuse"
    " nothing."
)


def review_mode(config: "GalaxyAppConfiguration") -> ReviewMode:
    """``refusing`` when stored reviews refuse jobs, ``reporting`` when tools are reviewed at load only, else ``off``."""
    if refuses_static_findings(config):
        return "refusing"
    return "reporting" if reviews_at_load(config) else "off"


def iter_loaded_tools(toolbox: "AbstractToolBox") -> Iterator[LoadedTool]:
    """Every loaded version of every tool; cached tools stay index-backed stubs."""
    yield from toolbox.all_tool_versions()


def tool_path(tool: LoadedTool) -> str | None:
    """The file a loaded tool came from, also when the cached toolbox built it from its store."""
    path: str | None = tool.config_file or getattr(tool, "stored_source_path", None)
    return path


def _identity(tool: LoadedTool) -> ToolIdentity:
    section_id, section_name = tool.get_panel_section()
    repository = None
    if shed := getattr(tool, "tool_shed", None):
        repository = ToolShedRepositoryRef(
            tool_shed=shed,
            owner=tool.repository_owner,
            name=tool.repository_name,
            changeset_revision=tool.installed_changeset_revision,
        )
    return ToolIdentity(
        tool_id=tool.id,
        version=tool.version,
        name=tool.name,
        guid=tool.guid,
        tool_type=tool.tool_type,
        tool_shed_repository=repository,
        panel_section_id=section_id,
        panel_section_name=section_name,
        config_file=tool_path(tool),
    )


def _exclusion(tool: LoadedTool, patch: ToolPatchInfo | None) -> str | None:
    if getattr(tool, "dynamic_tool", None) is not None:
        return DYNAMIC_TOOL
    reason: str | None = review_exclusion(tool_path(tool), tool.tool_type, patched=patched(patch))
    return reason


def assess_loaded_tool(
    toolbox: "AbstractToolBox", tool: LoadedTool, config: "GalaxyAppConfiguration", *, detail: bool = False
) -> ToolAssessment:
    """The assessment of a loaded tool from what it holds; ``detail`` adds a full review run now.

    Only a stored review of this Galaxy version counts as reviewed, and only while tools are reviewed at load:
    an older one, or one a read-only store kept with reviews off, is redone or dropped when the tool is
    materialized. The exclusion is computed only for a tool without a stored review. A cached tool's exclusion
    reads the declared ``tool_type`` of its index entry; a ``<type>`` element that picks another class is seen
    only on the detail page, which reads the materialized tool.
    """
    if detail:
        tool = toolbox.materialize_tool(tool, reason="detail")
    patch: ToolPatchInfo | None = tool.patch
    stored: StaticReview | None = tool.static_review
    notes = []
    if not reviews_at_load(config):
        stored = None
    elif stored is not None and stored.version != REVIEW_VERSION:
        notes.append(f"Its stored review is from Galaxy {stored.version}: it is reviewed again when it next loads.")
        stored = None
    result = assessment(
        _identity(tool),
        patch=patch,
        review=stored,
        exclusion=_exclusion(tool, patch) if stored is None else None,
        threshold=config.tool_security_refuse_static_findings_severity,
        refusing=refuses_static_findings(config),
    )
    result.notes.extend(notes)
    if detail:
        _add_review(result, tool, config)
    return result


def source_to_review(tool: "Tool") -> ToolSource:
    """The source a loaded tool runs: already patched and macro-expanded.

    ``Tool.__init__`` frees an XML source's element tree after parsing, so it is rebuilt from the retained
    string, as a stored source is.
    """
    source = tool.tool_source
    if getattr(source, "root", False) is None:
        source = get_tool_source(raw_tool_source=source.to_string(), tool_source_class=type(source).__name__)
    return source


def _add_review(result: ToolAssessment, tool: "Tool", config: "GalaxyAppConfiguration") -> None:
    try:
        source = source_to_review(tool)
        after = review_tool_source(source)
    except Exception as e:
        log.warning("Static security review of tool %s failed: %s", tool.id, e)
        result.notes.append(f"The review raised {type(e).__name__}: {e}")
        return
    result.review = review_model(after)
    if result.status == NOT_REVIEWED:
        # What refusal would do with this review, were tools reviewed when they load.
        review = StaticReview.of(after, REVIEW_VERSION)
        result.severities = review.severities
        result.max_severity = worst_severity(review.severities.values())
        result.dispositions = outstanding_rules(
            review.severities, config.tool_security_refuse_static_findings_severity, refusing=False
        )
        result.codes = review.codes
        result.notes.append(NOT_REVIEWED_AT_LOAD)
    if patched(tool.patch):
        result.patch_review = _patch_review(result, tool, source, after, config, tool.app.tool_patches)


def _patch_review(
    result: ToolAssessment,
    tool: "Tool",
    source: ToolSource,
    after: Report,
    config: "GalaxyAppConfiguration",
    db: ToolPatchDatabase | None,
) -> PatchReviewModel | None:
    path = tool_path(tool)
    if path is None:
        result.notes.append("The tool has no tool file: there is no review of the tool before its patches.")
        return None
    if not os.path.isfile(path):
        result.notes.append(f"The tool file {path} is gone: there is no review of the tool before its patches.")
        return None
    try:
        unpatched = get_tool_source(path, enable_beta_formats=getattr(config, "enable_beta_tool_formats", False))
        if db is not None:
            # The file as it is now, patched as at load: when it differs from the source the tool runs, the
            # file changed since the tool loaded and the comparison below mixes the two.
            repatched = apply_tool_patches(db, get_tool_source(path), tool.guid, path)
            if repatched.to_string() != source.to_string():
                result.notes.append(
                    f"The tool file {path} changed since the tool loaded: the review before its patches is of the"
                    " file as it is now."
                )
        before = review_tool_source(unpatched)
    except Exception as e:
        result.notes.append(f"The review of the tool file before its patches raised {type(e).__name__}: {e}")
        return None
    return patch_review_model(PatchReview(before=before, after=after, patched=source, patch=tool.patch))


def assess_tool_file(
    config: "GalaxyAppConfiguration",
    db: ToolPatchDatabase | None,
    path: StrPath,
    guid: str | None = None,
    *,
    detail: bool = False,
    threshold: str | None = None,
) -> ToolAssessment:
    """Parse, patch and review the tool file at ``path`` as Galaxy loads it, without a toolbox.

    It patches as the eager toolbox does (:func:`galaxy.tools.patches.apply_tool_patches`, the changeset checked
    out at ``path``) and leaves out what the reviews at load leave out (:func:`review_exclusion` on the patched
    source). ``threshold`` replaces the configured refusal severity in the dispositions. Without ``detail``, a
    tool left out is not reviewed.
    """
    tool_source = get_tool_source(
        config_file=path, enable_beta_formats=getattr(config, "enable_beta_tool_formats", False)
    )

    def exclusion(patched_source: ToolSource) -> str | None:
        reason: str | None = review_exclusion(
            path, built_tool_type(patched_source), patched=patched(patched_source.patch_state)
        )
        return reason

    return assess_tool_source(
        tool_source,
        patch_db=db,
        guid=guid,
        tool_path=os.fspath(path),
        threshold=threshold or config.tool_security_refuse_static_findings_severity,
        refusing=refuses_static_findings(config),
        exclusion=exclusion,
        version=REVIEW_VERSION,
        detail=detail,
    )


def assess_discovered_tool(
    config: "GalaxyAppConfiguration",
    db: ToolPatchDatabase | None,
    discovered: "DiscoveredTool",
    *,
    detail: bool = False,
    threshold: str | None = None,
) -> ToolAssessment:
    """:func:`assess_tool_file` of a tool that :func:`~galaxy.tools.source_store.discover.discover_tools` found.

    The identity is what the toolbox would load: a Tool Shed tool's id is its guid, with its repository, and a
    panel tool has its section.
    """
    result = assess_tool_file(config, db, discovered.path, discovered.guid, detail=detail, threshold=threshold)
    if discovered.guid:
        result.tool_id = discovered.guid
    if discovered.tool_shed:
        result.tool_shed_repository = ToolShedRepositoryRef(
            tool_shed=discovered.tool_shed,
            owner=discovered.repository_owner,
            name=discovered.repository_name,
            changeset_revision=discovered.installed_changeset_revision,
        )
    result.panel_section_id = discovered.section_id
    result.panel_section_name = discovered.section_name
    return result
