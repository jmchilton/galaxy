"""Build a :class:`~.model.ToolChain`: a repository's tools across its revisions, before and after their patches.

Each revision's XML tools are parsed and their macros expanded (nothing of them is run). A tool content is its
id, version and the sha256 of its expanded canonical XML; contents repeat across revisions, so each is patched and
reviewed once per set of patch files that applies to it (a per-changeset override can pick another), and the
review is cached on disk by content, analyser version and patch digest. Events are then derived per tool id, in
revision order, from the findings of the unpatched and patched contents.
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import (
    Iterable,
    Sequence,
)
from dataclasses import (
    dataclass,
    field,
)

from lxml import etree

from galaxy.tool_util.loader_directory import (
    find_possible_tools_from_path,
    looks_like_a_tool_xml,
)
from galaxy.tool_util.parser import get_tool_source
from galaxy.tool_util.parser.interface import ToolSource
from galaxy.tool_util.parser.xml import XmlToolSource
from galaxy.tool_util.patches import (
    patch_key,
    ToolPatchDatabase,
)
from galaxy.tool_util.patches.database import (
    ENGINE_VERSION,
    EXPOSED,
)
from galaxy.tool_util.patches.engine import (
    ALREADY_APPLIED,
    APPLIED,
    MISMATCH,
)
from galaxy.version import VERSION
from .model import (
    ChainContent,
    ChainError,
    ChainEvent,
    ChainOverride,
    ChainRepository,
    ChainRevision,
    EventKind,
    FixPoint,
    ToolChain,
    ToolChainSummary,
)
from .sources import Revision
from ..assessment import (
    assess_tool_source,
    BELOW_THRESHOLD,
    declared_exclusion,
    finding_identity,
    FindingIdentity,
    FindingModel,
    outstanding_rules,
    refusable_rules,
    REVIEW_FAILED,
    review_severities,
    REVIEWED,
    ReviewModel,
    ToolAssessment,
)
from ..charsets import (
    HIGH,
)
from ..directory import macros_outside
from ..vcs import write_private

log = logging.getLogger(__name__)
# The fixed_in of a review-finding advisory when no version without the findings is known.
NO_FIXED_VERSION = "none"

PATCH_EVENTS: dict[str, EventKind] = {
    APPLIED: "patch_applies",
    ALREADY_APPLIED: "patch_already_applied",
    MISMATCH: "patch_mismatch",
}


def expanded_sha256(tool_source: XmlToolSource) -> str:
    """sha256 of the expanded tool's canonical (C14N) XML, as the patch database's coverage records it."""
    return hashlib.sha256(etree.tostring(tool_source.root, method="c14n")).hexdigest()


def guid_prefix(repository: ChainRepository) -> str | None:
    """``<tool shed>/repos/<owner>/<name>`` of a Tool Shed repository, which shed patch keys are matched by."""
    if repository.tool_shed and repository.owner and repository.name:
        return f"{repository.tool_shed}/repos/{repository.owner}/{repository.name}"
    return None


class ReviewCache:
    """Assessments by content, analyser version and patch digest, in memory and (with ``directory``) on disk."""

    def __init__(self, directory: str | None = None) -> None:
        self.directory = directory
        self._memory: dict[str, ToolAssessment] = {}

    def _path(self, key: str) -> str | None:
        return os.path.join(self.directory, "reviews", f"{key}.json") if self.directory else None

    def get(self, key: str) -> ToolAssessment | None:
        if key in self._memory:
            return self._memory[key]
        path = self._path(key)
        if path and os.path.exists(path):
            try:
                with open(path) as fh:
                    found = ToolAssessment.model_validate_json(fh.read())
            except Exception as e:
                log.warning("ignoring the unreadable cached review %s: %s", path, e)
                return None
            self._memory[key] = found
            return found
        return None

    def put(self, key: str, value: ToolAssessment) -> None:
        self._memory[key] = value
        path = self._path(key)
        if path:
            write_private(path, value.model_dump_json().encode())


@dataclass
class _Found:
    """A tool at a revision."""

    revision: Revision
    content: ChainContent
    assessment: ToolAssessment


@dataclass
class _Row:
    """What a tool id is at one revision; a revision can hold more than one version of it."""

    revision: Revision
    found: list[_Found] = field(default_factory=list)

    @property
    def short(self) -> str:
        return self.revision.short

    def findings(self, unpatched: bool) -> dict[FindingIdentity, FindingModel]:
        found: dict[FindingIdentity, FindingModel] = {}
        for f in self.found:
            review = _unpatched(f.assessment) if unpatched else f.assessment.review
            for finding in review.findings if review else []:
                found.setdefault(finding_identity(finding), finding)
        return found


def _unpatched(a: ToolAssessment) -> ReviewModel | None:
    return a.patch_review.before if a.patch_review else a.review


def _refused(a: ToolAssessment) -> list[str]:
    """The rules of the patched content the refusal rule refuses at this run's threshold (its dispositions)."""
    return sorted(rule for rule, disposition in a.dispositions.items() if disposition != BELOW_THRESHOLD)


def _refused_unpatched(a: ToolAssessment, threshold: str) -> list[str]:
    """The rules the refusal rule would refuse in the content before its patches; none for a tool left out."""
    if a.status != REVIEWED:
        return []
    return refusable_rules(review_severities(_unpatched(a)), threshold)


def _tool_files(tree: str) -> list[str]:
    return sorted(p for p in find_possible_tools_from_path(tree, recursive=True) if looks_like_a_tool_xml(p))


def build_chain(
    revisions: Sequence[Revision],
    *,
    repository: ChainRepository,
    patch_db: ToolPatchDatabase | None = None,
    tool_ids: Iterable[str] | None = None,
    installed: Iterable[str] | None = None,
    cache: str | ReviewCache | None = None,
    threshold: str = HIGH,
) -> ToolChain:
    """The chain of ``revisions`` (oldest first) of ``repository``.

    ``tool_ids`` keeps only those tools. ``installed`` names the changesets a server has installed: they are
    marked, and only they are checked for exposure; without it, the installable revisions are, and without
    installability, the last revision. A finding at or above ``threshold`` makes a revision outstanding.
    """
    reviews = cache if isinstance(cache, ReviewCache) else ReviewCache(cache)
    wanted = set(tool_ids or [])
    installed_nodes = list(installed or [])
    chain = ToolChain(repository=repository, threshold=threshold)
    prefix = guid_prefix(repository)
    contents: dict[tuple[str, str | None, str], ChainContent] = {}
    found_at: list[_Found] = []
    for revision in revisions:
        chain.revisions.append(
            ChainRevision(
                node=revision.node,
                short=revision.short,
                rev=revision.rev,
                time=revision.time,
                installable=revision.installable,
                installed=any(_same_node(revision.node, node) for node in installed_nodes),
            )
        )
        for path in _tool_files(revision.tree):
            rel = os.path.relpath(path, revision.tree)
            try:
                tool_source = get_tool_source(path)
                if not isinstance(tool_source, XmlToolSource):
                    continue
                tool_id, version = tool_source.parse_id(), tool_source.parse_version()
            except Exception as e:
                chain.errors.append(ChainError(revision=revision.short, path=rel, error=f"{type(e).__name__}: {e}"))
                continue
            if not tool_id or (wanted and tool_id not in wanted):
                continue
            if outside := macros_outside(tool_source, revision.root or revision.tree):
                error = f"not reviewed: it imports macros from outside the archived tree ({len(outside)} files)"
                chain.errors.append(ChainError(revision=revision.short, path=rel, error=error))
                continue
            sha = expanded_sha256(tool_source)
            guid = f"{prefix}/{tool_id}/{version}" if prefix else None
            result = _assess(reviews, tool_source, sha, patch_db, guid, revision.changeset, threshold)
            result = result.model_copy(update={"guid": guid, "config_file": rel})
            key = (tool_id, version, sha)
            content = contents.get(key)
            if content is None:
                content = contents[key] = ChainContent(
                    tool_id=tool_id, version=version, expanded_sha256=sha, path=rel, revisions=[], assessment=result
                )
            content.revisions.append(revision.short)
            if result.patches != content.assessment.patches:
                _add_override(content, revision.short, result)
            found_at.append(_Found(revision, content, result))
    chain.contents = sorted(contents.values(), key=lambda c: (c.tool_id, c.revisions and _index(chain, c.revisions[0])))
    _derive(chain, found_at, threshold)
    return chain


def _same_node(node: str, other: str) -> bool:
    return node.startswith(other) or other.startswith(node)


def _index(chain: ToolChain, short: str) -> int:
    return next(i for i, r in enumerate(chain.revisions) if r.short == short)


def _add_override(content: ChainContent, short: str, result: ToolAssessment) -> None:
    for override in content.overrides:
        if override.assessment.patches == result.patches:
            override.revisions.append(short)
            return
    content.overrides.append(ChainOverride(revisions=[short], assessment=result))


def _assess(
    reviews: ReviewCache,
    tool_source: XmlToolSource,
    sha: str,
    patch_db: ToolPatchDatabase | None,
    guid: str | None,
    changeset: str | None,
    threshold: str,
) -> ToolAssessment:
    """The assessment of one content under the patch files chosen for ``changeset``, reviewed once."""
    digest = None
    if patch_db is not None and (key := patch_key(tool_source, guid)) is not None:
        # script_sha256 guards read the revision's scripts, so their outcome under its tree is in the key.
        tool_dir = os.path.dirname(os.path.abspath(tool_source.source_path)) if tool_source.source_path else None
        digest = patch_db.digest_for(key, changeset, tool_dir=tool_dir)
    cache_key = f"{sha}-{VERSION}-{ENGINE_VERSION}-{digest or 'none'}"
    found = reviews.get(cache_key)
    if found is None:
        found = _review(tool_source, patch_db, guid, changeset)
        reviews.put(cache_key, found)
    # The dispositions are of this run's threshold; the cache keeps no threshold.
    return found.model_copy(update={"dispositions": outstanding_rules(found.severities, threshold, refusing=False)})


def _review(
    tool_source: ToolSource, patch_db: ToolPatchDatabase | None, guid: str | None, changeset: str | None
) -> ToolAssessment:
    return assess_tool_source(
        tool_source,
        patch_db=patch_db,
        guid=guid,
        # An archived tree has no checkout: overrides are chosen by the revision's changeset alone.
        changeset=changeset or "",
        # Galaxy leaves interactive tools out of its reviews; offline, only the declared type can say so.
        exclusion=declared_exclusion,
        detail=True,
    )


def _candidates(chain: ToolChain) -> set[str]:
    """The revisions exposure is checked at: the installed, else the installable, else the last."""
    if any(r.installed for r in chain.revisions):
        return {r.short for r in chain.revisions if r.installed}
    if any(r.installable is not None for r in chain.revisions):
        return {r.short for r in chain.revisions if r.installable}
    return {chain.revisions[-1].short} if chain.revisions else set()


def _derive(chain: ToolChain, found_at: list[_Found], threshold: str) -> None:
    order = {r.short: i for i, r in enumerate(chain.revisions)}
    rows_by_tool: dict[str, dict[str, _Row]] = {}
    for found in found_at:
        tool_rows = rows_by_tool.setdefault(found.content.tool_id, {})
        tool_rows.setdefault(found.revision.short, _Row(found.revision)).found.append(found)
    candidates = _candidates(chain)
    for tool_id in sorted(rows_by_tool):
        rows = sorted(rows_by_tool[tool_id].values(), key=lambda row: order[row.short])
        summary = ToolChainSummary(tool_id=tool_id, revisions=[row.short for row in rows])
        chain.events.extend(_finding_events(tool_id, rows, summary))
        chain.events.extend(_patch_events(tool_id, rows))
        for row in rows:
            refused = sorted({rule for f in row.found for rule in _refused(f.assessment)})
            failed = [f for f in row.found if f.assessment.status == REVIEW_FAILED]
            advisories = [s for f in row.found for s in f.assessment.advisories_outstanding]
            if refused:
                summary.outstanding.append(row.short)
            elif any(_refused_unpatched(f.assessment, threshold) for f in row.found):
                summary.covered.append(row.short)
            if row.short in candidates and (refused or advisories or failed):
                summary.exposed.append(row.short)
                detail = ", ".join(
                    refused
                    + [f"advisory {s.advisory.code}" for s in advisories if s.advisory]
                    + [f"checks of {s.collection.name} fail" for s in advisories if s.state == EXPOSED]
                    + (["its review failed, so nothing is known"] if failed else [])
                )
                chain.events.append(
                    ChainEvent(
                        event="exposed",
                        tool_id=tool_id,
                        version=row.found[0].content.version,
                        revision=row.short,
                        detail=detail or "a security patch does not match",
                    )
                )
            for f in row.found:
                for state in f.assessment.patches:
                    if (
                        state.advisory
                        and state.advisory.fixed_in
                        and state.advisory.fixed_in != NO_FIXED_VERSION
                        and state.advisory.fixed_in not in summary.advisory_fixed_in
                    ):
                        summary.advisory_fixed_in.append(state.advisory.fixed_in)
        chain.events.extend(_drift_events(tool_id, chain.contents, order))
        chain.summary.append(summary)
    chain.events.sort(key=lambda e: (e.tool_id, order.get(e.revision, 0)))


def _finding_events(tool_id: str, rows: list[_Row], summary: ToolChainSummary) -> list[ChainEvent]:
    """A finding of the unpatched content is introduced where it appears, and fixed upstream where it goes away
    for good."""
    events = []
    # A revision whose review failed says nothing: its findings are unknown, not gone.
    rows = [row for row in rows if all(f.assessment.status != REVIEW_FAILED for f in row.found)]
    seen = [row.findings(unpatched=True) for row in rows]
    for i, row in enumerate(rows):
        version = row.found[0].content.version
        previous = seen[i - 1] if i else {}
        for identity, finding in seen[i].items():
            if identity not in previous:
                events.append(_finding_event("finding_introduced", tool_id, version, row.short, finding))
        for identity, finding in previous.items():
            if identity not in seen[i] and all(identity not in later for later in seen[i + 1 :]):
                events.append(_finding_event("fixed_upstream", tool_id, version, row.short, finding))
                summary.fixed_upstream.append(
                    FixPoint(rule=finding.rule, severity=finding.severity, revision=row.short)
                )
    return events


def _finding_event(
    event: EventKind, tool_id: str, version: str | None, short: str, finding: FindingModel
) -> ChainEvent:
    return ChainEvent(
        event=event,
        tool_id=tool_id,
        version=version,
        revision=short,
        rule=finding.rule,
        severity=finding.severity,
        finding=finding,
    )


def _patch_events(tool_id: str, rows: list[_Row]) -> list[ChainEvent]:
    """A range of consecutive revisions per patch file, change kind and state (applied, already applied,
    mismatch)."""
    events: list[ChainEvent] = []
    open_ranges: dict[tuple[str, str, str], ChainEvent] = {}
    for row in rows:
        here = set()
        for f in row.found:
            for state in f.assessment.patches:
                if state.state not in PATCH_EVENTS:
                    continue
                key = (f"{state.collection.name}:{state.path}", state.kind, state.state)
                here.add(key)
                if key in open_ranges:
                    open_ranges[key].last_revision = row.short
                else:
                    event = ChainEvent(
                        event=PATCH_EVENTS[state.state],
                        tool_id=tool_id,
                        version=f.content.version,
                        revision=row.short,
                        last_revision=row.short,
                        patch=key[0],
                        kind=state.kind,
                        detail=state.detail,
                    )
                    open_ranges[key] = event
                    events.append(event)
        for key in [k for k in open_ranges if k not in here]:
            del open_ranges[key]
    return events


def _drift_events(tool_id: str, contents: list[ChainContent], order: dict[str, int]) -> list[ChainEvent]:
    """One id and version with more than one content: where the second and later contents first appear."""
    events = []
    by_version: dict[str | None, list[ChainContent]] = {}
    for content in contents:
        if content.tool_id == tool_id:
            by_version.setdefault(content.version, []).append(content)
    for version, same in by_version.items():
        if len(same) < 2:
            continue
        same.sort(key=lambda c: order[c.revisions[0]])
        for content in same[1:]:
            events.append(
                ChainEvent(
                    event="same_version_drift",
                    tool_id=tool_id,
                    version=version,
                    revision=content.revisions[0],
                    detail=f"content {content.expanded_sha256[:12]} after "
                    + ", ".join(c.expanded_sha256[:12] for c in same if c is not content),
                )
            )
    return events


__all__ = ("build_chain", "expanded_sha256", "guid_prefix", "ReviewCache")
