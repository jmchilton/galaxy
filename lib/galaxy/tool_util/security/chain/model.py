"""The ``galaxy-tool-security-chain`` document: a repository's tools across its revisions."""

from __future__ import annotations

from typing import (
    Final,
    Literal,
)

from pydantic import BaseModel

from galaxy.tool_util.patches.model import ChangeKind
from galaxy.version import VERSION
from ..assessment import (
    FindingModel,
    ToolAssessment,
)
from ..charsets import HIGH

CHAIN_FORMAT: Final = "galaxy-tool-security-chain"
CHAIN_FORMAT_VERSION: Final = 1

SourceKind = Literal["toolshed", "hg", "git", "trees"]
EventKind = Literal[
    "finding_introduced",
    "fixed_upstream",
    "patch_applies",
    "patch_already_applied",
    "patch_mismatch",
    "exposed",
    "same_version_drift",
]
EVENT_KINDS: tuple[EventKind, ...] = (
    "finding_introduced",
    "fixed_upstream",
    "patch_applies",
    "patch_already_applied",
    "patch_mismatch",
    "exposed",
    "same_version_drift",
)


class ChainRepository(BaseModel):
    """Where the revisions came from: a Tool Shed repository, a local hg clone, a git directory or archived trees."""

    kind: SourceKind
    tool_shed: str | None = None
    owner: str | None = None
    name: str | None = None
    # The local clone or directory of trees.
    path: str | None = None
    # The directory of a git repository the tools are in.
    subdir: str | None = None


class ChainRevision(BaseModel):
    node: str
    short: str
    # The local revision number of an hg clone.
    rev: int | None = None
    time: str | None = None
    # Whether the Tool Shed can install the revision; None when not known.
    installable: bool | None = None
    installed: bool = False


class ChainOverride(BaseModel):
    """The assessment of a content at revisions whose tool patches differ from its first (a per-changeset override)."""

    revisions: list[str]
    assessment: ToolAssessment


class ChainContent(BaseModel):
    """One expanded tool content: the same id, version and canonical XML, at every revision that has it."""

    tool_id: str
    version: str | None = None
    # sha256 of the expanded tool's canonical (C14N) XML, the digest the patch database's coverage records.
    expanded_sha256: str
    # The tool file, relative to the repository root, at its first revision.
    path: str
    revisions: list[str]
    # At its first revision, with its full review and, when a patch applied, the review before it.
    assessment: ToolAssessment
    overrides: list[ChainOverride] = []

    def assessment_at(self, short: str) -> ToolAssessment:
        for override in self.overrides:
            if short in override.revisions:
                return override.assessment
        return self.assessment


class ChainEvent(BaseModel):
    event: EventKind
    tool_id: str
    version: str | None = None
    revision: str
    # The last revision of a range (patch events).
    last_revision: str | None = None
    rule: str | None = None
    severity: str | None = None
    finding: FindingModel | None = None
    # The patch file (``collection:path``) and change kind of a patch event.
    patch: str | None = None
    kind: ChangeKind | None = None
    detail: str | None = None


class FixPoint(BaseModel):
    """Where a finding of the unpatched content went away for good."""

    rule: str
    severity: str
    revision: str


class ToolChainSummary(BaseModel):
    tool_id: str
    # The revisions that have the tool.
    revisions: list[str] = []
    # Revisions whose patched content has a finding at or above the threshold.
    outstanding: list[str] = []
    # Revisions whose unpatched content has one and whose patched content has none.
    covered: list[str] = []
    exposed: list[str] = []
    fixed_upstream: list[FixPoint] = []
    # The fixed_in of the advisories of the tool's patch files, to read next to the derived fix points.
    advisory_fixed_in: list[str] = []


class ChainError(BaseModel):
    revision: str
    path: str | None = None
    error: str


class ToolChain(BaseModel):
    format: Literal["galaxy-tool-security-chain"] = CHAIN_FORMAT
    format_version: Literal[1] = CHAIN_FORMAT_VERSION
    review_version: str = VERSION
    # Findings at or above it make a revision outstanding or exposed.
    threshold: str = HIGH
    repository: ChainRepository
    revisions: list[ChainRevision] = []
    contents: list[ChainContent] = []
    events: list[ChainEvent] = []
    summary: list[ToolChainSummary] = []
    errors: list[ChainError] = []
    notes: list[str] = []


__all__ = (
    "CHAIN_FORMAT",
    "CHAIN_FORMAT_VERSION",
    "ChainContent",
    "ChainError",
    "ChainEvent",
    "ChainOverride",
    "ChainRepository",
    "ChainRevision",
    "EVENT_KINDS",
    "EventKind",
    "FixPoint",
    "SourceKind",
    "ToolChain",
    "ToolChainSummary",
)
