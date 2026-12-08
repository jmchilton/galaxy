"""What the tool security admin pages, API and reports say about one tool: its patches, findings and status.

A :class:`ToolAssessment` says whether a tool was reviewed, which of its findings are *outstanding* (left after
every tool patch, on a tool the reviews do not leave out) and what each would do under the refusal rule, which
uncheckable codes its review has, and which of its security patch units leave it exposed. The admin API builds
them from loaded tools (:mod:`galaxy.tools.security_assessment`); :func:`assess_tool_source` builds one from a
parsed tool, for command line reports and planemo. Nothing here imports Galaxy's app.

Outstanding findings and advisories tell an attacker which tools of a server are open: only admins see them.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import (
    Callable,
    Iterable,
)
from dataclasses import asdict
from typing import (
    Final,
    Literal,
)

from pydantic import (
    BaseModel,
)

from galaxy.tool_util.parser.interface import ToolSource
from galaxy.tool_util.patches import (
    PatchState,
    ToolPatchDatabase,
    ToolPatchInfo,
)
from galaxy.tool_util.patches.database import (
    ADVISORY,
    EXPOSED,
)
from galaxy.tool_util.patches.engine import (
    APPLIED,
    MISMATCH,
)
from galaxy.tool_util.patches.model import SECURITY
from galaxy.version import VERSION
from . import review_tool_source
from .charsets import (
    HIGH,
    worst,
)
from .classify import (
    classify,
    DESCRIPTIONS as CODE_DESCRIPTIONS,
)
from .patch_review import (
    PatchReview,
    review_patches,
)
from .refusal import StaticReview
from .report import (
    CAPABILITY,
    Finding,
    Report,
    sorted_refs,
    VULNERABILITY,
)
from .rules import (
    DESCRIPTIONS as RULE_DESCRIPTIONS,
    VULNERABILITY_RULES,
)

# Bump when ToolAssessment or the models it holds change shape: reports and API consumers read it.
ASSESSMENT_FORMAT_VERSION: Final = 1

# A tool's review status.
REVIEWED: Final = "reviewed"
NOT_REVIEWED: Final = "not_reviewed"
REVIEW_FAILED: Final = "review_failed"
EXCLUDED: Final = "excluded"
ReviewStatus = Literal["reviewed", "not_reviewed", "review_failed", "excluded"]
REVIEW_STATUSES: tuple[ReviewStatus, ...] = (REVIEWED, NOT_REVIEWED, REVIEW_FAILED, EXCLUDED)

# What an outstanding finding's rule does under the refusal rule.
REFUSED: Final = "refused"
WOULD_REFUSE: Final = "would_refuse"
BELOW_THRESHOLD: Final = "below_threshold"
Disposition = Literal["refused", "would_refuse", "below_threshold"]
DISPOSITIONS: tuple[Disposition, ...] = (REFUSED, WOULD_REFUSE, BELOW_THRESHOLD)

FindingKind = Literal["vulnerability", "capability"]


class SourceRefModel(BaseModel):
    """Where a value a finding is about comes from: the input (``cond.param``) and how it is read."""

    accessor: str
    param: str | None = None
    key: str | None = None


class FindingModel(BaseModel):
    """One finding of a review: a rule, where it is, and which inputs it reads."""

    rule: str
    kind: FindingKind
    severity: str
    message: str
    location: str = "command"
    line: int | None = None
    more_lines: list[int] = []
    expr: str | None = None
    source: str | None = None
    context: str | None = None
    # Whether a character test on a job's values can tell that the finding applies.
    checkable: bool = False
    # The paths of the tool inputs whose values the finding is about (``cond.param``).
    params: list[str] = []
    # Characters of a value that leave the place it is written; ``requires`` must also be present.
    breakout: list[str] = []
    requires: list[str] = []
    # Characters of a value that close or open quotes where it is written.
    closes: list[str] = []
    # Every source of the value, sorted: with ``rule``, ``location`` and ``context``, what identifies the finding
    # across a patch or a change of the tool (:func:`finding_identity`).
    refs: list[SourceRefModel] = []

    @classmethod
    def of(cls, finding: Finding) -> FindingModel:
        return cls(
            rule=finding.rule,
            kind="vulnerability" if finding.kind == VULNERABILITY else "capability",
            severity=finding.severity,
            message=finding.message,
            location=finding.location,
            line=finding.line,
            more_lines=list(finding.more_lines),
            expr=finding.expr,
            source=finding.source,
            context=finding.context,
            checkable=finding.checkable,
            params=sorted({ref.param for ref in finding.refs if ref.param}),
            breakout=sorted(finding.breakout),
            requires=sorted(finding.requires),
            closes=sorted(finding.closes),
            refs=[SourceRefModel(**asdict(ref)) for ref in sorted_refs(finding.refs)],
        )


FindingIdentity = tuple[str, str, str, str | None, tuple[tuple[str, str | None, str | None], ...] | str | None]


def finding_identity(finding: FindingModel) -> FindingIdentity:
    """:func:`~.patch_review.finding_match` of a finding model: what is the same finding before and after a change.

    A finding that moved to another line is the same finding; one that reads another input, or the same input in
    another way, is not.
    """
    kind = VULNERABILITY if finding.kind == "vulnerability" else CAPABILITY
    where = (finding.rule, kind, finding.location, finding.context)
    if kind == CAPABILITY:
        return (*where, finding.message)
    refs = tuple((ref.accessor, ref.param, ref.key) for ref in finding.refs)
    return (*where, refs or finding.expr)


class UncheckableModel(BaseModel):
    """An uncheckable code of a review, and why this tool has it (``classify.DESCRIPTIONS`` says what it means)."""

    code: str
    reason: str


class ReviewModel(BaseModel):
    """The full review of one tool source."""

    tool_id: str | None = None
    max_severity: str | None = None
    findings: list[FindingModel] = []
    codes: list[UncheckableModel] = []
    # Template locations whose values no character test can judge, with why.
    uncheckable_locations: dict[str, str] = {}
    # Template parts the review could not follow.
    unanalyzed: list[str] = []


class PatchReviewModel(BaseModel):
    """The review of a tool before its tool patches, and what the patches changed (``review`` is after)."""

    before: ReviewModel
    cleared: list[FindingModel] = []
    introduced: list[FindingModel] = []
    notes_added: list[str] = []


class ToolShedRepositoryRef(BaseModel):
    tool_shed: str
    owner: str | None = None
    name: str | None = None
    changeset_revision: str | None = None


class ToolIdentity(BaseModel):
    """Which tool version an assessment is of, and where it was loaded from."""

    tool_id: str
    version: str | None = None
    name: str | None = None
    guid: str | None = None
    tool_type: str | None = None
    tool_shed_repository: ToolShedRepositoryRef | None = None
    panel_section_id: str | None = None
    panel_section_name: str | None = None
    config_file: str | None = None


class ToolAssessment(ToolIdentity):
    """What the tool security reviews and tool patches say about one tool version."""

    status: ReviewStatus
    # Why the reviews leave the tool out, when ``status`` is excluded.
    exclusion: str | None = None
    # What the review raised, when ``status`` is review_failed.
    error: str | None = None
    # The Galaxy version whose analyser made the review.
    review_version: str | None = None
    patches: list[PatchState] = []
    # The worst severity of each rule of the review of the patched source: the outstanding findings.
    severities: dict[str, str] = {}
    max_severity: str | None = None
    # The rules whose findings refuse the tool's jobs now.
    refused_rules: list[str] = []
    dispositions: dict[str, Disposition] = {}
    codes: list[str] = []
    # Security patch units that leave the tool exposed: mismatched (unless the file's checks pass), with a vulnerable
    # advisory, or a collection's failing checks.
    advisories_outstanding: list[PatchState] = []
    # The full review of the patched source and, when a patch applied, the review before it: on request only.
    review: ReviewModel | None = None
    patch_review: PatchReviewModel | None = None
    notes: list[str] = []


class AssessmentSummary(BaseModel):
    """Counts over assessments; each ``by_disposition`` and ``patch_states`` count is of tools."""

    tools: int = 0
    by_status: dict[str, int] = {}
    by_exclusion: dict[str, int] = {}
    by_disposition: dict[str, int] = {}
    with_codes: int = 0
    with_outstanding_advisories: int = 0
    patch_states: dict[str, int] = {}


class RuleDescription(BaseModel):
    rule: str
    kind: FindingKind
    description: str


class CodeDescription(BaseModel):
    code: str
    description: str


def rule_kind(rule: str) -> FindingKind:
    return "vulnerability" if rule in VULNERABILITY_RULES else "capability"


def rule_catalog() -> list[RuleDescription]:
    """Every rule the review reports, with its kind and what it means."""
    return [
        RuleDescription(rule=str(rule), kind=rule_kind(rule), description=description)
        for rule, description in RULE_DESCRIPTIONS.items()
    ]


def code_catalog() -> list[CodeDescription]:
    """Every uncheckable code, with what it means."""
    return [CodeDescription(code=str(code), description=description) for code, description in CODE_DESCRIPTIONS.items()]


def review_model(report: Report) -> ReviewModel:
    """The full review of ``report``, with its uncheckable codes (:func:`~.classify.classify` runs once)."""
    classification = classify(report)
    return ReviewModel(
        tool_id=report.tool_id,
        max_severity=report.max_severity,
        findings=[FindingModel.of(f) for f in report.sorted()],
        codes=[
            UncheckableModel(code=str(code), reason=reason) for code, reason in sorted(classification.reasons.items())
        ],
        uncheckable_locations=classification.unchecked_locations,
        unanalyzed=list(report.unanalyzed),
    )


def patch_review_model(review: PatchReview) -> PatchReviewModel:
    return PatchReviewModel(
        before=review_model(review.before),
        cleared=[FindingModel.of(f) for f in review.cleared],
        introduced=[FindingModel.of(f) for f in review.introduced],
        notes_added=review.notes_added,
    )


def outstanding_rules(severities: dict[str, str], threshold: str, refusing: bool) -> dict[str, Disposition]:
    """What each rule of a review does under the refusal rule at ``threshold``.

    At or above the threshold, a rule is ``refused`` when refusal is on, else ``would_refuse``; below it,
    ``below_threshold``. Refusal is decided per rule by its worst severity, as
    :meth:`~.refusal.StaticReview.refused_rules` does.
    """
    over: Disposition = REFUSED if refusing else WOULD_REFUSE
    refusable = set(refusable_rules(severities, threshold))
    return {rule: over if rule in refusable else BELOW_THRESHOLD for rule in sorted(severities)}


def refusable_rules(severities: dict[str, str], threshold: str) -> list[str]:
    """The rules of a review (rule -> worst severity) that the refusal rule refuses at ``threshold``.

    It is :meth:`~.refusal.StaticReview.refused_rules`, the refusal rule itself, so dispositions, reports and
    chains follow it when it changes.
    """
    return sorted(StaticReview(severities=severities, version="").refused_rules(threshold))


def review_severities(review: ReviewModel | None) -> dict[str, str]:
    """The worst severity of each rule of a review, as :class:`~.refusal.StaticReview` keeps it."""
    severities: dict[str, str] = {}
    for finding in review.findings if review else []:
        severities[finding.rule] = worst(severities.get(finding.rule, finding.severity), finding.severity)
    return dict(sorted(severities.items()))


# The tool types offline reviews leave out, as declared; Galaxy decides from the class it builds a tool as
# (galaxy.tools.security_refusal.review_exclusion), which a <type> element can change.
DECLARED_EXCLUSIONS: Final = {"interactive": "it is an interactive tool"}


def declared_exclusion(tool_source: ToolSource) -> str | None:
    """Why the reviews leave out a tool, from its declared ``tool_type`` alone, for offline callers."""
    return DECLARED_EXCLUSIONS.get(tool_source.parse_tool_type() or "")


def outstanding_advisories(patch: ToolPatchInfo | None) -> list[PatchState]:
    """The patch units that leave a tool exposed: a security unit that mismatched, unless its file's checks pass, a
    vulnerable advisory, or an ``exposed`` state.

    A mismatched security unit whose file's checks pass on the loaded tool is not outstanding: the tool was fixed
    some other way. With no checks, or with failing checks, it is. Its generated advisory says only that whether the
    tool is vulnerable is unknown, which passing checks settle; an advisory that says the tool is vulnerable still
    counts. A vulnerable advisory counts on an applied unit too: in a file with ops, it describes the content after
    the ops (a partial fix, or review findings the ops leave). An already applied unit has no advisory, and a
    skipped one is for another Galaxy release: neither is outstanding. The patch database can describe holes the
    review cannot see, so a tool with no finding can still have one. A mismatched security unit whose file has its
    own advisory gives two states, the mismatch and the file's advisory, each listed by these rules. An ``exposed``
    state is a collection's checks finding what its patch fixes still in the loaded tool, whichever file loaded it;
    it is listed beside the states of the file it comes from.
    """
    if patch is None:
        return []
    return [state for state in patch.states if _outstanding(state)]


def _outstanding(state: PatchState) -> bool:
    if state.state == EXPOSED:
        return True
    vulnerable = state.advisory.vulnerable if state.advisory is not None else None
    if state.state == MISMATCH and state.checks == "passed":
        # Fixed some other way: only an advisory that says the tool is vulnerable keeps it.
        return vulnerable is True
    if state.kind == SECURITY and state.state == MISMATCH:
        return True
    return state.state in (MISMATCH, ADVISORY, APPLIED) and bool(vulnerable)


def worst_severity(severities: Iterable[str]) -> str | None:
    found: str | None = None
    for severity in severities:
        found = severity if found is None else worst(found, severity)
    return found


def patched(patch: ToolPatchInfo | None) -> bool:
    """True when a tool patch changed the tool: one of its units applied."""
    return bool(patch and any(state.state == APPLIED for state in patch.states))


def assessment(
    identity: ToolIdentity,
    *,
    patch: ToolPatchInfo | None,
    review: StaticReview | None,
    exclusion: str | None = None,
    threshold: str = HIGH,
    refusing: bool = False,
) -> ToolAssessment:
    """The assessment of a tool from its patch states and its stored review (None when it was not reviewed).

    ``exclusion`` is why the reviews leave the tool out; such a tool has no outstanding findings. ``refusing``
    says that the tool's jobs are refused by ``review`` at ``threshold``.
    """
    result = ToolAssessment(
        **identity.model_dump(),
        status=NOT_REVIEWED,
        patches=list(patch.states) if patch else [],
        advisories_outstanding=outstanding_advisories(patch),
    )
    if exclusion is not None:
        result.status, result.exclusion = EXCLUDED, exclusion
    elif review is not None:
        result.review_version = review.version
        if review.error is not None:
            result.status, result.error = REVIEW_FAILED, review.error
        else:
            result.status = REVIEWED
            result.severities = dict(review.severities)
            result.max_severity = worst_severity(review.severities.values())
            result.refused_rules = review.refused_rules(threshold) if refusing else []
            result.dispositions = outstanding_rules(review.severities, threshold, refusing)
            result.codes = list(review.codes)
    return result


# Why the reviews leave a tool out, or a function of its patched source that says so (None: they review it).
Exclusion = str | Callable[[ToolSource], str | None] | None


def tool_identity(tool_source: ToolSource, *, guid: str | None = None, tool_path: str | None = None) -> ToolIdentity:
    """The identity of a parsed tool, as offline reports give it (no panel section, no repository)."""
    return ToolIdentity(
        tool_id=tool_source.parse_id() or "",
        version=tool_source.parse_version(),
        name=tool_source.parse_name(),
        guid=guid,
        # As Galaxy names the class it builds a tool without one as.
        tool_type=tool_source.parse_tool_type() or "default",
        config_file=tool_path or (str(tool_source.source_path) if tool_source.source_path else None),
    )


def reviewed_assessment(
    identity: ToolIdentity,
    after: Report,
    *,
    patch: ToolPatchInfo | None = None,
    patch_review: PatchReview | None = None,
    exclusion: str | None = None,
    threshold: str = HIGH,
    refusing: bool = False,
    version: str = VERSION,
    detail: bool = True,
) -> ToolAssessment:
    """The assessment of a tool from the review of its patched source, ``after``, which the caller already ran.

    ``patch_review`` is the review before the patches; it is kept only when a patch applied. With ``detail``, the
    assessment holds both reviews in full.
    """
    result = assessment(
        identity,
        patch=patch,
        review=StaticReview.of(after, version),
        exclusion=exclusion,
        threshold=threshold,
        refusing=refusing,
    )
    if detail:
        result.review = review_model(after)
        result.patch_review = patch_review_model(patch_review) if patch_review and patched(patch) else None
    return result


def failed_assessment(
    identity: ToolIdentity,
    error: BaseException,
    *,
    patch: ToolPatchInfo | None = None,
    exclusion: str | None = None,
    version: str = VERSION,
) -> ToolAssessment:
    """The assessment of a tool whose review raised ``error``: ``review_failed``, which refuses nothing."""
    result = assessment(
        identity, patch=patch, review=StaticReview(error=type(error).__name__, version=version), exclusion=exclusion
    )
    result.notes.append(f"The review raised {type(error).__name__}: {error}")
    return result


def assess_tool_source(
    tool_source: ToolSource,
    *,
    patch_db: ToolPatchDatabase | None = None,
    guid: str | None = None,
    tool_path: str | None = None,
    changeset: str | None = None,
    threshold: str = HIGH,
    refusing: bool = False,
    exclusion: Exclusion = None,
    version: str = VERSION,
    detail: bool = True,
) -> ToolAssessment:
    """Patch ``tool_source`` with ``patch_db`` (when given), review the patched source, and assess it.

    With ``detail``, the assessment has the full review of the patched source and, when a patch applied, the
    review before it. ``guid``, ``tool_path`` and ``changeset`` choose the patch files as
    :meth:`~galaxy.tool_util.patches.ToolPatchDatabase.apply_patches` does. Offline callers have no exclusions
    unless they pass one (Galaxy's are :func:`galaxy.tools.security_refusal.review_exclusion`); a callable gets
    the patched source. Without ``detail``, a tool the exclusion leaves out is not reviewed.
    """
    identity = tool_identity(tool_source, guid=guid, tool_path=tool_path)
    patched_source = tool_source

    def reason() -> str | None:
        return exclusion(patched_source) if callable(exclusion) else exclusion

    before: PatchReview | None = None
    try:
        if patch_db is not None and detail:
            before = review_patches(tool_source, patch_db, guid, tool_path=tool_path, changeset=changeset)
            patched_source, after = before.patched, before.after
        else:
            if patch_db is not None:
                patched_source = patch_db.apply_patches(
                    tool_source, guid=guid, tool_path=tool_path, changeset=changeset
                )
            if not detail and (excluded := reason()):
                # Nothing of a review is outstanding for a tool the reviews leave out.
                return assessment(identity, patch=patched_source.patch_state, review=None, exclusion=excluded)
            after = review_tool_source(patched_source)
    except Exception as e:
        return failed_assessment(identity, e, patch=patched_source.patch_state, exclusion=reason(), version=version)
    return reviewed_assessment(
        identity,
        after,
        patch=patched_source.patch_state,
        patch_review=before,
        exclusion=reason(),
        threshold=threshold,
        refusing=refusing,
        version=version,
        detail=detail,
    )


def summarize(assessments: Iterable[ToolAssessment]) -> AssessmentSummary:
    """Counts by status, exclusion and disposition, and of tools with codes, advisories and each patch state."""
    summary = AssessmentSummary()
    by_status: Counter[str] = Counter()
    by_exclusion: Counter[str] = Counter()
    by_disposition: Counter[str] = Counter()
    patch_states: Counter[str] = Counter()
    for a in assessments:
        summary.tools += 1
        by_status[a.status] += 1
        if a.exclusion is not None:
            by_exclusion[a.exclusion] += 1
        by_disposition.update(set(a.dispositions.values()))
        patch_states.update({state.state for state in a.patches})
        summary.with_codes += bool(a.codes)
        summary.with_outstanding_advisories += bool(a.advisories_outstanding)
    summary.by_status = {status: by_status[status] for status in REVIEW_STATUSES}
    summary.by_exclusion = dict(sorted(by_exclusion.items()))
    summary.by_disposition = {disposition: by_disposition[disposition] for disposition in DISPOSITIONS}
    summary.patch_states = dict(sorted(patch_states.items()))
    return summary


__all__ = (
    "ASSESSMENT_FORMAT_VERSION",
    "AssessmentSummary",
    "assess_tool_source",
    "assessment",
    "failed_assessment",
    "finding_identity",
    "FindingIdentity",
    "CodeDescription",
    "code_catalog",
    "Disposition",
    "Exclusion",
    "FindingModel",
    "outstanding_advisories",
    "outstanding_rules",
    "refusable_rules",
    "review_severities",
    "declared_exclusion",
    "DECLARED_EXCLUSIONS",
    "patch_review_model",
    "patched",
    "PatchReviewModel",
    "review_model",
    "ReviewModel",
    "reviewed_assessment",
    "ReviewStatus",
    "rule_catalog",
    "rule_kind",
    "RuleDescription",
    "summarize",
    "SourceRefModel",
    "ToolAssessment",
    "tool_identity",
    "ToolIdentity",
    "ToolShedRepositoryRef",
    "UncheckableModel",
    "worst_severity",
)
