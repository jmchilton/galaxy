"""Pick the patch collection for each tool, apply its patch to tool sources under a site policy, and run the checks
of every collection with a file for the tool (reporting those this Galaxy can't read, which don't run)."""

import hashlib
import logging
import os
import re
import stat
import threading
from collections import Counter
from collections.abc import (
    Callable,
    Sequence,
)
from dataclasses import (
    dataclass,
    field,
    replace,
)
from enum import StrEnum
from functools import partial
from typing import (
    Any,
    Final,
    get_args,
    NamedTuple,
)

from lxml import etree

from galaxy.tool_util.parser.factory import get_tool_source
from galaxy.tool_util.parser.interface import ToolSource
from galaxy.tool_util.parser.xml import XmlToolSource
from galaxy.util import ElementTree
from .checks import (
    failed_checks,
    warn_unreadable_checks,
)
from .codes import (
    DEPENDENCY_CHANGES_DISABLED,
    GENERATED_CODES,
    render_message,
    REPRODUCIBILITY_ABOVE_CAP,
    REVISION_MISMATCH,
)
from .collection import (
    CollectionError,
    PatchCollection,
)
from .engine import (
    ALREADY_APPLIED,
    APPLIED,
    EarlierUnit,
    evaluate_unit,
    MISMATCH,
    MismatchReason,
    PatchUnit,
    plan_op_units,
    plan_units,
    SKIPPED,
    UnitMismatch,
    UnitResult,
)
from .hg import (
    find_repository_dir,
    read_working_parent,
)
from .keys import (
    is_shed_key,
    key_string,
    patch_key,
    PatchKey,
)
from .model import (
    AdvisoryInfo,
    CHANGE_KINDS,
    ChangeKind,
    ChecksOutcome,
    CodeEntry,
    CollectionRef,
    CollectionSummary,
    COMPAT,
    FileKind,
    level_index,
    NEEDED_FROM_PATTERN,
    op_touches_dependencies,
    PatchCheck,
    PatchFile,
    PatchOp,
    PatchPolicy,
    PatchState,
    PatchStateName,
    PYTHON2TO3,
    ReproducibilityLevel,
    ScriptGuard,
    SECURITY,
    ToolPatchCollectionsSummary,
    ToolPatchInfo,
    UpstreamInfo,
    Vulnerable,
)

log = logging.getLogger(__name__)

# Bump when the engine's results change for unchanged patch files, so stored patched sources re-patch. This
# applies from the first release; changes before it (such as accepting files without an upstream entry) don't bump.
ENGINE_VERSION = 1

BUILTIN = "builtin"
BUILTIN_COLLECTION_DIR = os.path.join(os.path.dirname(__file__), "builtin")
ADVISORY: Final = "advisory"
EXPOSED: Final = "exposed"
SHADOWED: Final = "shadowed"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _tool_dir(tool_path: str | None) -> str | None:
    """The directory of a tool's file: ``$__tool_directory__``, where script_sha256 paths are resolved."""
    return os.path.dirname(os.path.abspath(tool_path)) if tool_path else None


def _open_nonblocking(path: str, flags: int) -> int:
    # Should the file become a FIFO after the type check, opening it must not block the tool load.
    return os.open(path, flags | os.O_NONBLOCK)


class ScriptGuardOutcome(StrEnum):
    """How the installed script a file's script_sha256 guard names compares with it (:class:`ScriptGuardResult`)."""

    MATCH = "match"
    # the script differs, is missing, isn't a regular file, resolves outside the tool directory or can't be read
    MISMATCH = "mismatch"
    # no tool directory is known, so the script can't be found
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ScriptGuardResult:
    """One script_sha256 check: why it failed (None when the script matches), and its outcome.

    A file's ops apply only on a match: an unknown outcome mismatches every unit, as a mismatch does.
    """

    failure: str | None
    outcome: ScriptGuardOutcome


def _guard_mismatch(failure: str) -> ScriptGuardResult:
    return ScriptGuardResult(failure, ScriptGuardOutcome.MISMATCH)


def check_script_guard(guard: ScriptGuard, tool_dir: str | None) -> ScriptGuardResult:
    """Check the installed script ``guard`` names under ``tool_dir``, the tool's directory (None when unknown).

    The path is resolved with symlinks followed, and refused when it ends up outside the tool directory. Only a
    regular file is opened, and it is only read, never run.
    """
    script = f"the installed script {guard.path}"
    if tool_dir is None:
        return ScriptGuardResult(
            f"no tool directory is known, so {script} can't be checked against script_sha256",
            ScriptGuardOutcome.UNKNOWN,
        )
    root = os.path.realpath(tool_dir)
    resolved = os.path.realpath(os.path.join(root, guard.path))
    if os.path.commonpath([root, resolved]) != root:
        return _guard_mismatch(f"{script} resolves outside the tool directory")
    try:
        st = os.stat(resolved)
        if not stat.S_ISREG(st.st_mode):
            return _guard_mismatch(f"{script} is not a regular file")
        with open(resolved, "rb", opener=_open_nonblocking) as f:
            opened = os.fstat(f.fileno())
            if (opened.st_dev, opened.st_ino) != (st.st_dev, st.st_ino):
                return _guard_mismatch(f"{script} changed while it was checked")
            sha256 = hashlib.file_digest(f, "sha256").hexdigest()
    except FileNotFoundError:
        return _guard_mismatch(f"{script} is missing")
    except OSError as e:
        return _guard_mismatch(f"can't read {script}: {e.strerror or e}")
    if sha256 != guard.sha256:
        return _guard_mismatch(f"{script} differs from the one in script_sha256 (sha256 {sha256})")
    return ScriptGuardResult(None, ScriptGuardOutcome.MATCH)


@dataclass
class _ScriptCheck:
    """script_sha256 checks under one tool directory, each guard checked once.

    One check serves a whole apply, so the states and the digest recorded with them see the same script.
    """

    tool_dir: str | None
    _results: dict[tuple[str, str], ScriptGuardResult] = field(default_factory=dict, init=False)

    def check(self, guard: ScriptGuard) -> ScriptGuardResult:
        k = (guard.path, guard.sha256)
        if k not in self._results:
            self._results[k] = check_script_guard(guard, self.tool_dir)
        return self._results[k]

    def failure(self, guard: ScriptGuard) -> str | None:
        return self.check(guard).failure


def _dirstate_signature(repo_dir: str) -> tuple[int, int, int] | None:
    """Changes when hg rewrites the dirstate (e.g. ``hg update`` after a shed update)."""
    try:
        st = os.stat(os.path.join(repo_dir, ".hg", "dirstate"))
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


@dataclass
class _Input:
    """The tree the supplying collection's file sees, with its expanded sha256 computed on demand."""

    tree: ElementTree
    text: Callable[[], str]
    _sha256: str | None = field(default=None, init=False)

    def sha256(self) -> str:
        if self._sha256 is None:
            self._sha256 = _sha256(self.text())
        return self._sha256


class _FileRef(NamedTuple):
    """A collection's file for a key: its path in the collection, and whether it is a per-changeset override."""

    rel: str
    override: bool


@dataclass
class _FileResult:
    states: list[PatchState]
    tree: ElementTree | None
    # the file these states come from or, without states, the last file tried
    source: _FileRef | None = None


@dataclass(frozen=True)
class _CheckSource:
    """A collection's file whose checks run on the tool as finally loaded."""

    collection: PatchCollection
    rel: str
    digest: str
    # None when the file fails to load and only its checks are read
    patch: PatchFile | None
    # the checks this Galaxy reads, which run
    checks: list[PatchCheck]
    # the labels of the file's checks this Galaxy can't read, which don't run
    unreadable: list[str]

    def run_checks(self, root: etree._Element) -> list[str] | None:
        """The reasons of the file's checks that fail on ``root``; None when it has no checks. Warns once in this
        process about the file's checks this Galaxy can't read."""
        return _run_checks(root, self.checks, self.unreadable, self.collection, self.rel)


def _run_checks(
    root: etree._Element,
    checks: Sequence[PatchCheck],
    unreadable: Sequence[str],
    collection: PatchCollection | CollectionRef,
    rel: str,
) -> list[str] | None:
    """The reasons of a file's ``checks`` that fail on ``root``; None when it has no checks, readable or not. Warns
    once in this process about the file's checks this Galaxy can't read (``unreadable``, their labels)."""
    if unreadable:
        warn_unreadable_checks(_collection_label(collection), rel, unreadable)
    elif not checks:
        return None
    return failed_checks(root, checks)


# --- one patch file ---


@dataclass(frozen=True)
class UnitEvaluation:
    """One unit of a patch file's ops (the ops of one kind) as :func:`evaluate_patch_file` evaluated it."""

    kind: ChangeKind
    # the unit's ops as indexes into the file's ops, in order; empty when needed_from gated out every op of the kind.
    # A UnitMismatch's op_index indexes this tuple; an undoes_earlier_unit mismatch's earlier_op_index indexes the
    # ops of the unit whose kind is its earlier_unit
    ops: tuple[int, ...]
    # the engine's result; None when the unit is skipped (needed_from gated out every op)
    result: UnitResult | None
    # the tree the unit is evaluated on (for a skipped unit, the one it would be): the caller's tree for the first
    # unit, then the result.tree of the last unit taken into the tool (the same object, not a copy). Evaluation never
    # changes it; it is shared with that result, later units and FileEvaluation.tree, so don't change it either
    input_tree: ElementTree


@dataclass(frozen=True)
class FileEvaluation:
    """What one patch file gives a tool (:func:`evaluate_patch_file`)."""

    # the patch states, as ToolPatchDatabase reports them for the file
    states: tuple[PatchState, ...]
    # the patched tree, when a unit applied; None when the tool loads as it is. The same object as the result.tree of
    # the last unit taken into the tool and any later unit's input_tree: shared with the units, so copy it before
    # changing it
    tree: ElementTree | None
    # the file's units, in the order they are evaluated (python2to3, security, compat)
    units: tuple[UnitEvaluation, ...]
    # the outcome of the file's script_sha256 guard; None when it has none
    script_guard: ScriptGuardResult | None


@dataclass(frozen=True)
class OpsEvaluation:
    """What a sequence of ops gives a tool, unit by unit (:func:`evaluate_ops`)."""

    # the patched tree, when a unit applied; None when the tool loads as it is. The same object as the result.tree of
    # the last unit taken into the tool and any later unit's input_tree: shared with the units, so copy it before
    # changing it
    tree: ElementTree | None
    # the units, in the order they are evaluated (python2to3, security, compat); a unit's ops index the ops given
    units: tuple[UnitEvaluation, ...]
    # the outcome of the script_sha256 guard; None when none is given
    script_guard: ScriptGuardResult | None


def _check_series(galaxy_series: str | None, name: str = "galaxy_series") -> None:
    if galaxy_series is not None and not re.match(NEEDED_FROM_PATTERN, galaxy_series):
        raise ValueError(f"{name} must be a release series like '26.1', not {galaxy_series!r}")


def _state(
    key: PatchKey,
    collection: CollectionRef,
    rel: str,
    digest: str,
    patch: PatchFile | None,
    kind: ChangeKind,
    name: PatchStateName,
    **fields: Any,
) -> PatchState:
    unit_fields = _unit_fields(patch, kind) if patch is not None else {}
    return PatchState(
        state=name,
        kind=kind,
        key=key_string(key),
        collection=collection,
        path=rel,
        digest=digest,
        **{**unit_fields, **fields},
    )


def _unit_fields(patch: PatchFile, kind: ChangeKind) -> dict[str, Any]:
    upstream = [
        UpstreamInfo(**u.model_dump(exclude_unset=True)) for u in patch.upstream if patch.upstream_kind(u) == kind
    ]
    if not patch.ops_of_kind(kind):
        return {"upstream": upstream}
    if not patch.policy_governs(kind):
        return {"upstream": upstream, "reproducibility": "identical"}
    return {
        "upstream": upstream,
        "reproducibility": patch.reproducibility,
        "reproducibility_doc": patch.reproducibility_doc,
        "changes_dependencies": patch.changes_dependencies,
    }


def _demotion(patch: PatchFile, unit: PatchUnit, policy: PatchPolicy) -> str | None:
    """Generated code when site policy blocks an applicable unit."""
    if not patch.policy_governs(unit.kind):
        return None
    level = patch.reproducibility
    if level is not None and level_index(level) > level_index(policy.reproducibility):
        return REPRODUCIBILITY_ABOVE_CAP
    touches = any(op_touches_dependencies(op.body) for op in unit.ops)
    if patch.changes_dependencies and touches and not policy.dependency_changes:
        return DEPENDENCY_CHANGES_DISABLED
    return None


def _generated(code: str, kind: ChangeKind, patch: PatchFile, key: PatchKey) -> AdvisoryInfo:
    entry = GENERATED_CODES[code]
    level = entry.level if kind == SECURITY or entry.level == "info" else "consider"
    fixed_in = patch.advisory.fixed_in if patch.advisory else None
    vulnerable: Vulnerable | None = None
    if kind == SECURITY:
        vulnerable = "unknown" if code == REVISION_MISMATCH else True
    message = render_message(entry.message, fixed_in=fixed_in, version=key[-1], reproducibility=patch.reproducibility)
    return AdvisoryInfo(
        code=code,
        level=level,
        action=entry.actions[0],
        fixed_in=fixed_in,
        vulnerable=vulnerable,
        message=message,
    )


def _file_advisory(patch: PatchFile, key: PatchKey, code: Callable[[str], CodeEntry | None]) -> AdvisoryInfo | None:
    advisory = patch.advisory
    if advisory is None:
        return None
    entry = code(advisory.code)
    message = None
    if entry is not None:
        message = render_message(
            entry.message, fixed_in=advisory.fixed_in, version=key[-1], reproducibility=patch.reproducibility
        )
    return AdvisoryInfo(
        code=advisory.code,
        level=entry.level if entry else None,
        action=advisory.action,
        fixed_in=advisory.fixed_in,
        vulnerable=advisory.vulnerable,
        reason=advisory.reason,
        message=message,
    )


def _exposed_state(
    key: PatchKey,
    collection: CollectionRef,
    rel: str,
    digest: str,
    patch: PatchFile | None,
    failed: list[str],
    unreadable: Sequence[str],
    shadowed_by: PatchCollection | None = None,
) -> PatchState:
    details = []
    if shadowed_by is not None:
        details.append(f"shadowed by {_collection_label(shadowed_by)}")
    if patch is None:
        details.append("the file doesn't load, only its checks ran")
    return _state(
        key,
        collection,
        rel,
        digest,
        patch,
        SECURITY,
        EXPOSED,
        detail="; ".join(details) or None,
        **_checks_fields(failed, unreadable),
    )


def _with_checks(
    states: list[PatchState],
    failed: list[str],
    unreadable: Sequence[str],
    exposed: Callable[[list[str]], PatchState],
) -> list[PatchState]:
    """A file's states with the outcome of its checks (the reasons of those that fail, the labels of those this
    Galaxy can't read) on its security unit's states, then ``exposed`` when one fails."""
    fields = _checks_fields(failed, unreadable)
    states = [s.model_copy(update=fields) if s.kind == SECURITY else s for s in states]
    if failed:
        states.append(exposed(failed))
    return states


def _no_code(code: str) -> CodeEntry | None:
    return None


class _UnitStep(NamedTuple):
    unit: PatchUnit
    evaluation: UnitEvaluation
    # the generated code site policy holds an applied unit back with (it then stays out of the tool); None otherwise
    demotion: str | None


def _no_demotion(unit: PatchUnit) -> str | None:
    return None


def _unit_loop(
    units: Sequence[PatchUnit],
    tree: ElementTree,
    *,
    guard: ScriptGuardResult | None,
    every_rule: bool,
    demotion: Callable[[PatchUnit], str | None] = _no_demotion,
) -> tuple[list[_UnitStep], ElementTree]:
    """Evaluate the units in turn, each on the tree the units taken into the tool before it leave: the steps, and the
    tree the last unit taken leaves (``tree`` itself when none is).

    A failed script guard mismatches every unit without evaluating it. An applied unit that ``demotion`` holds back
    stays out of the tool. Every unit's ops must still read as applied once a later unit applies (``earlier``).
    """
    guard_failure = guard.failure if guard is not None else None
    steps: list[_UnitStep] = []
    patched = tree
    # The units whose change the tree holds: a later unit may not undo them.
    earlier: list[EarlierUnit] = []
    for unit in units:
        if unit.skipped:
            steps.append(_UnitStep(unit, UnitEvaluation(unit.kind, unit.indexes, None, patched), None))
            continue
        bodies = [op.body for op in unit.ops]
        if guard_failure is not None:
            guarded = UnitMismatch(MismatchReason.SCRIPT_GUARD)
            result = UnitResult(MISMATCH, detail=guard_failure, mismatch=guarded, mismatches=(guarded,))
        else:
            result = evaluate_unit(patched, bodies, earlier, every_rule=every_rule)
        held_back = demotion(unit) if result.state == APPLIED else None
        steps.append(_UnitStep(unit, UnitEvaluation(unit.kind, unit.indexes, result, patched), held_back))
        if result.state == ALREADY_APPLIED:
            earlier.append(EarlierUnit(unit.kind, tuple(bodies)))
        elif result.state == APPLIED and held_back is None:
            assert result.tree is not None
            patched = result.tree
            earlier.append(EarlierUnit(unit.kind, tuple(bodies)))
    return steps, patched


def evaluate_ops(
    ops: Sequence[PatchOp],
    tree: ElementTree,
    *,
    kind: FileKind | None = None,
    needed_from: str | None = None,
    galaxy_series: str | None = None,
    script_sha256: ScriptGuard | None = None,
    tool_dir: str | None = None,
    every_rule: bool = True,
) -> OpsEvaluation:
    """Evaluate ops on a tool unit by unit as Galaxy does, from the ops alone (no patch file, collection or key).

    For tools that hold a patch file that isn't complete or valid yet: each op must be a valid :class:`PatchOp`
    (``PatchOp.model_validate``), and nothing else of the file is needed. ``kind`` and ``needed_from`` stand for the
    file's: ``kind`` is the kind of an op without one (a file kind; ``mixed`` or None gives no default, so every op
    needs its own), and ``needed_from`` gates a compat op without its own. ``galaxy_series`` (``'26.1'``) gates compat
    ops by needed_from; None evaluates every op. ``script_sha256`` is the file's script guard, checked under
    ``tool_dir`` (the tool's directory; without one the outcome is unknown and every unit mismatches, as at load).

    What it does is what :func:`evaluate_patch_file` does with a file's units, with the same code: the ops of each
    kind form a unit (python2to3, then security, then compat), each evaluated on the tree the units before it leave,
    with every unit rule (:func:`evaluate_unit`: the ops apply, are idempotent, keep their selector counts, keep the
    parameter model and don't undo an earlier unit); a unit whose every op needed_from gates out is skipped. Each
    applied unit is taken into the tool, as under Galaxy's default site policy; for a valid file the units are those
    of ``evaluate_patch_file(patch, tree, ..., policy=PatchPolicy())``. With ``every_rule`` (the default), each
    mismatched unit lists every rule it breaks, not only the first.

    What it doesn't do: the patch file's own rules (:func:`validate_patch_data`: a mixed file's kinds, compat ops
    needing needed_from, python2to3 op shapes, reproducibility and changes_dependencies), site policy demotions,
    advisories, patch states and checks. A compat op with no needed_from runs on every series; an op of another kind
    is never gated, whatever its needed_from.

    ``tree`` is never changed. Raises ValueError for an op without a kind (and no default), an unknown ``kind``, or a
    ``needed_from`` or ``galaxy_series`` that isn't a release series.
    """
    if kind is not None and kind != "mixed" and kind not in CHANGE_KINDS:
        raise ValueError(f"kind must be one of {[*CHANGE_KINDS, 'mixed']}, not {kind!r}")
    _check_series(needed_from, "needed_from")
    _check_series(galaxy_series)
    default: ChangeKind | None = None if kind == "mixed" else kind
    for i, op in enumerate(ops):
        if op.kind is None and default is None:
            raise ValueError(f"op {i} needs kind: no default kind is given")

    def op_kind(op: PatchOp) -> ChangeKind:
        op_kind = op.kind or default
        assert op_kind is not None
        return op_kind

    def op_needed_from(op: PatchOp) -> str | None:
        return (op.needed_from or needed_from) if op_kind(op) == COMPAT else None

    guard = check_script_guard(script_sha256, tool_dir) if script_sha256 is not None else None
    units = plan_op_units(ops, op_kind, op_needed_from, galaxy_series)
    steps, patched = _unit_loop(units, tree, guard=guard, every_rule=every_rule)
    return OpsEvaluation(patched if patched is not tree else None, tuple(step.evaluation for step in steps), guard)


def _evaluate_file(
    patch: PatchFile,
    tree: ElementTree,
    *,
    key: PatchKey,
    collection: CollectionRef,
    rel: str,
    sha256: str,
    policy: PatchPolicy,
    galaxy_series: str | None,
    scripts: _ScriptCheck,
    code: Callable[[str], CodeEntry | None],
    every_rule: bool = False,
) -> FileEvaluation:
    """The states of one file's units on ``tree``, without its checks."""

    def state(kind: ChangeKind, name: PatchStateName, **fields: Any) -> PatchState:
        return _state(key, collection, rel, sha256, patch, kind, name, **fields)

    file_advisory = _file_advisory(patch, key, code)
    # The ops are written for the installed script the guard names: any other script mismatches every unit.
    guard = scripts.check(patch.script_sha256) if patch.script_sha256 else None
    states: list[PatchState] = []
    units = plan_units(patch, galaxy_series)
    steps, patched = _unit_loop(
        units, tree, guard=guard, every_rule=every_rule, demotion=lambda unit: _demotion(patch, unit, policy)
    )
    for unit, evaluation, demotion in steps:
        result = evaluation.result
        if result is None:
            states.append(state(unit.kind, SKIPPED))
            continue
        advisory = file_advisory if patch.advisory_kind == unit.kind else None
        if result.state == ALREADY_APPLIED:
            states.append(state(unit.kind, ALREADY_APPLIED))
        elif result.state == APPLIED and demotion is None:
            states.append(state(unit.kind, APPLIED, advisory=advisory))
        else:
            # Demoted or mismatched: the generated advisory, then the file's own.
            if demotion is not None:
                states.append(state(unit.kind, ADVISORY, advisory=_generated(demotion, unit.kind, patch, key)))
            else:
                # A python2to3 mismatch leaves the tool on Galaxy's runtime path: nothing for an admin to do.
                generated = None if unit.kind == PYTHON2TO3 else _generated(REVISION_MISMATCH, unit.kind, patch, key)
                states.append(state(unit.kind, MISMATCH, advisory=generated, detail=result.detail))
            if advisory is not None:
                states.append(state(unit.kind, ADVISORY, advisory=advisory))
    advisory_kind = patch.advisory_kind
    if file_advisory is not None and advisory_kind is not None and advisory_kind not in {u.kind for u in units}:
        states.append(state(advisory_kind, ADVISORY, advisory=file_advisory))
    units_evaluated = tuple(step.evaluation for step in steps)
    return FileEvaluation(tuple(states), patched if patched is not tree else None, units_evaluated, guard)


def evaluate_patch_file(
    patch: PatchFile,
    tree: ElementTree,
    *,
    key: PatchKey,
    collection: CollectionRef,
    path: str,
    sha256: str,
    policy: PatchPolicy | None = None,
    galaxy_series: str | None = None,
    tool_dir: str | None = None,
    code: Callable[[str], CodeEntry | None] | None = None,
    run_checks: bool = True,
    every_rule: bool = True,
) -> FileEvaluation:
    """Evaluate one patch file on a tool as Galaxy does, without a :class:`ToolPatchDatabase`.

    Gives the states :meth:`ToolPatchDatabase.apply_patches` reports when this file supplies the tool's patch and no
    other collection holds its key: each unit's state (applied, already applied, mismatch, skipped), the generated
    and the file's own advisories, policy demotions, the script_sha256 guard and, with ``run_checks``, the outcome
    of the file's checks on the tool as it loads (patched when a unit applied, else ``tree``) and ``exposed`` when
    one fails. A check this Galaxy can't read (``PatchFile.unreadable_checks``) doesn't run: the security unit's
    states list it in ``unreadable_checks`` and give ``checks`` as ``unreadable`` unless another check fails, also
    for a file whose checks Galaxy can't read at all. The database computes its states with this function's code,
    and the units are evaluated with the code of :func:`evaluate_ops` (the same unit loop, plus the policy
    demotions).

    ``tree`` is the unpatched, macro-expanded tool; it is never changed. ``key`` is the tool's patch key, and
    ``collection``, ``path`` (relative to the collection root) and ``sha256`` (of the file's content) name the file
    in the states. ``policy`` defaults to Galaxy's default site policy. ``galaxy_series`` (``'26.1'``) gates compat
    ops by needed_from; None evaluates every op. ``tool_dir`` is the tool's directory, where the script_sha256
    guard's script is found; without one the guard's outcome is unknown and every unit mismatches, as at load.
    ``code`` looks up a ``codes.yml`` entry for the file's advisory (``PatchCollection.code``); None reads as a
    collection without codes. With ``every_rule`` (the default), each mismatched unit's ``result.mismatches`` lists
    every rule it breaks (:func:`evaluate_unit`), not only the first; the states are the same either way, since the
    first rule broken decides them. A unit refused by the script guard isn't evaluated, so the guard is its one
    mismatch.

    Which file applies is the caller's choice: Galaxy uses a collection's override for the checked-out changeset
    when its ``advisory.expanded_sha256``, if any, is the sha256 of the unpatched tool's text and its security unit
    (or, without one, its compat unit) doesn't mismatch, else the version file. Shadowing by other collections and
    their checks aren't evaluated here.

    Logs only what evaluating logs at load: a check lxml can't evaluate counts as failing, with one warning per
    selector in the process (:func:`failed_checks`); with ``run_checks``, one warning per file in the process naming
    the checks Galaxy can't read, shared with the database's (the same collection, path and checks warn once); and a
    debug line when the unpatched tool's parameter model can't be built (with ``every_rule``, also for a unit another
    rule already refused, where load doesn't compare the models). Raises ValueError for a ``galaxy_series`` that
    isn't a release series.
    """
    _check_series(galaxy_series)
    evaluation = _evaluate_file(
        patch,
        tree,
        key=key,
        collection=collection,
        rel=path,
        sha256=sha256,
        policy=policy or PatchPolicy(),
        galaxy_series=galaxy_series,
        scripts=_ScriptCheck(tool_dir),
        code=code or _no_code,
        every_rule=every_rule,
    )
    if not run_checks:
        return evaluation
    loaded = evaluation.tree if evaluation.tree is not None else tree
    unreadable = patch.unreadable_checks
    failed = _run_checks(loaded.getroot(), patch.checks or [], unreadable, collection, path)
    if failed is None:
        return evaluation
    states = _with_checks(
        list(evaluation.states),
        failed,
        unreadable,
        lambda failed: _exposed_state(key, collection, path, sha256, patch, failed, unreadable),
    )
    return replace(evaluation, states=tuple(states))


class ToolPatchDatabase:
    """Ordered patch collections plus the site policy and the running Galaxy release series.

    For each key the first collection with a file for it (a version file or any per-changeset override) supplies
    the patch; later collections with a file for the key are shadowed, their ops ignored for that tool. The checks
    of every collection with a file for the key run on the tool as finally loaded, shadowed ones included, so a
    tool's digest covers the files of every such collection.
    """

    def __init__(
        self,
        collections: Sequence[PatchCollection],
        policy: PatchPolicy | None = None,
        galaxy_series: str | None = None,
    ) -> None:
        _check_series(galaxy_series)
        self.collections = list(collections)
        self.policy = policy or PatchPolicy()
        self.galaxy_series = galaxy_series
        self._active = [c for c in self.collections if c.has_patches]
        self._changesets: dict[str, tuple[tuple[int, int, int] | None, str | None]] = {}
        self._changeset_lock = threading.Lock()
        self._state_counts: Counter[str] = Counter()
        self._counts_lock = threading.Lock()
        # (key, exposed files as (collection name, version, path, failing checks' reasons)) warned about
        self._warned_exposures: set[tuple[str, tuple[tuple[str, str, str, tuple[str, ...]], ...]]] = set()
        self._warned_lock = threading.Lock()
        self._warn_shared_names()
        self._log_shadowed_keys()

    def _holders(self, key: PatchKey) -> list[PatchCollection]:
        """The active collections with a file for key, in order: the first supplies its patch, the rest are shadowed."""
        return [c for c in self._active if c.has_key(key)]

    def _warn_shared_names(self) -> None:
        by_name: dict[str, list[PatchCollection]] = {}
        for c in self.collections:
            by_name.setdefault(c.name, []).append(c)
        for name, same in by_name.items():
            if len(same) > 1:
                log.warning(
                    "tool patches: collections %s share the name %s; patch states don't tell them apart",
                    ", ".join(c.root for c in same),
                    name,
                )

    def _log_shadowed_keys(self) -> None:
        if len(self._active) < 2:
            return
        keys: set[PatchKey] = set()
        for c in self._active:
            keys.update(c.keys())
        for key in sorted(keys):
            supplier, *shadowed = self._holders(key)
            if shadowed:
                log.debug(
                    "tool patches: %s from %s; shadows %s",
                    key_string(key),
                    _collection_label(supplier),
                    ", ".join(_collection_label(c) for c in shadowed),
                )

    # --- digests and summaries ---

    def _policy_bytes(self) -> bytes:
        parts = (ENGINE_VERSION, self.policy.reproducibility, self.policy.dependency_changes, self.galaxy_series or "")
        return "\0".join(map(str, parts)).encode()

    def digest_for(self, key: PatchKey, changeset: str | None = None, *, tool_dir: str | None = None) -> str | None:
        """sha256 over the files for key and changeset of every collection holding key, the supplying collection's
        codes, the policy and series; None when no collection has a file for them.

        Each collection's files are its override for the changeset and its version file, folded in by collection,
        path and content: the supplier's patch comes from one of them, and the checks of any of them may run on the
        tool. So adding or changing a check in any collection changes the digest, and digest-keyed caches load the
        tool again. The tool itself isn't parsed, so a shadowed collection's override counts whatever content it is
        for. The names and versions of the collections holding key are folded in, in order, so reordering them
        changes the digest.

        The supplier's script_sha256 guards are folded in as their outcome under ``tool_dir``, so a script that
        changes on disk under an unchanged tool file changes the digest, and digest-keyed caches check it again.
        """
        return self._digest(key, changeset, _ScriptCheck(tool_dir))

    def _digest(self, key: PatchKey, changeset: str | None, scripts: _ScriptCheck) -> str | None:
        holders = self._holders(key)
        files = [(i, holder, rel) for i, holder in enumerate(holders) for rel in _files_for(holder, key, changeset)]
        if not files:
            return None
        supplier = holders[0]
        h = hashlib.sha256()
        h.update(f"{len(holders)}\0".encode())
        for holder in holders:
            h.update(f"{holder.name}\0{holder.version}\0".encode())
        for i, holder, rel in files:
            h.update(f"{i}\0{holder.name}\0{rel}\0{holder.file_sha256(rel) or ''}\0".encode())
            if holder is supplier and (guard := holder.script_guard(rel)) is not None:
                h.update(f"script_sha256\0{scripts.failure(guard) or 'matches'}\0".encode())
        h.update(f"{supplier.codes_sha256}\0".encode())
        h.update(self._policy_bytes())
        if changeset and any(holder.override_for(key, changeset) is not None for holder in holders):
            h.update(b"\0" + changeset.encode("ascii"))
        return h.hexdigest()

    def collections_summary(self) -> ToolPatchCollectionsSummary:
        return ToolPatchCollectionsSummary(
            collections=[CollectionSummary(name=c.name, version=c.version, digest=c.digest) for c in self.collections],
            policy=self.policy,
            galaxy_series=self.galaxy_series,
        )

    def token(self) -> str:
        """Changes whenever any collection's content, the policy, the series or the engine version changes."""
        return _sha256(f"{ENGINE_VERSION}\0" + self.collections_summary().model_dump_json())

    # --- applying ---

    def changeset_for(self, key: PatchKey, tool_path: str | None) -> str | None:
        """Checked-out changeset of the repository holding tool_path (a file or directory) when an override could apply.

        Every collection's overrides for the key count: the supplier's for its ops, the others' for their checks.
        """
        if not is_shed_key(key):
            return None
        if not any(c.has_overrides(key) for c in self._holders(key)):
            return None
        return self._checked_out_changeset(tool_path)

    def tool_digest(self, key: PatchKey, tool_path: str | None = None) -> str | None:
        """The digest :meth:`apply_patches` records for key, computed without parsing the tool."""
        return self.digest_for(key, self.changeset_for(key, tool_path), tool_dir=_tool_dir(tool_path))

    def apply_patches(
        self,
        tool_source: ToolSource,
        guid: str | None = None,
        tool_path: str | None = None,
        changeset: str | None = None,
    ) -> ToolSource:
        """Patched source (or ``tool_source`` itself when no op applied), with ``patch_state`` set on any match.

        Per-changeset overrides are chosen by ``changeset`` when given (a tool archived from a repository, which
        has no checkout), else by the changeset checked out where ``tool_path`` lies (:meth:`changeset_for`).
        """
        if not self._active or not isinstance(tool_source, XmlToolSource):
            return tool_source
        key = patch_key(tool_source, guid)
        if key is None:
            return tool_source
        holders = self._holders(key)
        if not holders:
            return tool_source
        supplier, *others = holders
        tool_path = tool_path or tool_source.source_path
        if changeset is None:
            changeset = self.changeset_for(key, tool_path)
        tool_dir = _tool_dir(tool_path)
        scripts = _ScriptCheck(tool_dir)
        current = _Input(tree=tool_source.xml_tree, text=tool_source.to_string)
        result = self._apply_collection(supplier, key, changeset, current, scripts)
        if others and not result.states:
            log.warning(
                "tool patches: %s loads unpatched: %s has no usable file for it and shadows %s",
                key_string(key),
                _collection_label(supplier),
                ", ".join(_collection_label(c) for c in others),
            )
        loaded_root = (result.tree if result.tree is not None else current.tree).getroot()
        states = self._supplier_states(supplier, key, result, current, loaded_root, others)
        states += self._shadowed_states(
            others, supplier, key, changeset, current, loaded_root, supplier_reported=bool(result.states)
        )
        exposed = [state for state in states if state.state == EXPOSED]
        if exposed:
            self._warn_exposed(key, exposed)
        info = ToolPatchInfo(key=key, digest=self._digest(key, changeset, scripts), states=states)
        patched: ToolSource = tool_source
        if result.tree is not None:
            patched = get_tool_source(
                xml_tree=result.tree, config_file=tool_source.source_path, macro_paths=tool_source.macro_paths
            )
        patched.patch_state = info
        with self._counts_lock:
            self._state_counts.update(state.state for state in states)
        for state in states:
            _log_state(state)
        return patched

    def state_counts(self) -> Counter[str]:
        """Patch states this database has reported so far in this process."""
        with self._counts_lock:
            return Counter(self._state_counts)

    def summary(self, since: Counter[str] | None = None) -> str:
        """One line naming the collections and counting the patch states reported (after ``since``)."""
        collections = ", ".join(f"{c.name} {c.version} digest {c.digest[:12]}" for c in self.collections) or "none"
        counts = self.state_counts()
        counts.subtract(since or Counter())
        tally = ", ".join(f"{name} {counts[name]}" for name in get_args(PatchStateName))
        return f"tool patches: {collections}; {tally}"

    def _checked_out_changeset(self, start: str | None) -> str | None:
        if not start:
            return None
        repo_dir = find_repository_dir(start if os.path.isdir(start) else os.path.dirname(start))
        if repo_dir is None:
            log.debug("tool patches: no Mercurial repository above %s, using version files", start)
            return None
        signature = _dirstate_signature(repo_dir)
        with self._changeset_lock:
            cached = self._changesets.get(repo_dir)
            if cached is None or cached[0] != signature:
                cached = (signature, read_working_parent(repo_dir))
                self._changesets[repo_dir] = cached
            return cached[1]

    def _apply_collection(
        self,
        c: PatchCollection,
        key: PatchKey,
        changeset: str | None,
        current: _Input,
        scripts: _ScriptCheck,
    ) -> _FileResult:
        version_rel = c.version_file(key)
        override_rel = c.override_for(key, changeset)
        override = None
        if override_rel is not None:
            override = self._apply_file(c, key, override_rel, current, scripts, override=True)
            if override is not None and _override_usable(override.states):
                return override
            if version_rel is None:
                return override or _FileResult([], None, _FileRef(override_rel, override=True))
            log.info(
                "tool patches: %s override %s not used, falling back to %s", key_string(key), override_rel, version_rel
            )
        if version_rel is None:
            return _FileResult([], None)
        fallback = self._apply_file(c, key, version_rel, current, scripts)
        if fallback is not None:
            return fallback
        unloaded = c.unloaded(version_rel)
        if override is not None and not (unloaded is not None and unloaded.checks):
            # A version file that gives nothing leaves the override's states and checks. One that fails to load but
            # holds checks of its own stays the collection's one file for checks, so they still run.
            return override
        return _FileResult([], None, _FileRef(version_rel, override=False))

    def _apply_file(
        self,
        c: PatchCollection,
        key: PatchKey,
        rel: str,
        current: _Input,
        scripts: _ScriptCheck,
        override: bool = False,
    ) -> _FileResult | None:
        loaded = c.load(rel)
        if loaded is None:
            return None
        patch = loaded.patch
        expected_sha256 = patch.advisory.expanded_sha256 if patch.advisory else None
        if override and expected_sha256 and expected_sha256 != current.sha256():
            log.info("tool patches: %s override %s is for other content, ignored", key_string(key), rel)
            return None

        evaluation = _evaluate_file(
            patch,
            current.tree,
            key=key,
            collection=_ref(c),
            rel=rel,
            sha256=loaded.sha256,
            policy=self.policy,
            galaxy_series=self.galaxy_series,
            scripts=scripts,
            code=c.code,
        )
        return _FileResult(list(evaluation.states), evaluation.tree, _FileRef(rel, override))

    # --- checks ---

    def _check_source(self, c: PatchCollection, ref: _FileRef, current: _Input) -> _CheckSource | None:
        """The file ``ref`` names as a source of checks: None when it can't be read, or is an override for other
        content.

        A file that fails to load still gives the checks it holds when they validate on their own.
        """
        rel = ref.rel
        loaded = c.load(rel)
        if loaded is not None:
            patch = loaded.patch
            expected_sha256 = patch.advisory.expanded_sha256 if patch.advisory else None
            source = _CheckSource(c, rel, loaded.sha256, patch, patch.checks or [], patch.unreadable_checks)
        else:
            unloaded = c.unloaded(rel)
            if unloaded is None:
                return None
            expected_sha256 = unloaded.expanded_sha256
            source = _CheckSource(c, rel, unloaded.sha256, None, unloaded.checks or [], unloaded.unreadable_checks)
        if ref.override and expected_sha256 and expected_sha256 != current.sha256():
            return None
        return source

    def _shadowed_source(
        self, c: PatchCollection, key: PatchKey, changeset: str | None, current: _Input
    ) -> _CheckSource | None:
        """A shadowed collection's file for the tool, as the supplier would select it: its override for the
        changeset when that is for this content and loads, else its version file, else an override for this content
        that fails to load (its checks that validate on their own). Its ops don't run, so whether they would apply
        doesn't matter."""
        override_rel = c.override_for(key, changeset)
        override = None
        if override_rel is not None:
            override = self._check_source(c, _FileRef(override_rel, override=True), current)
            if override is not None and override.patch is not None:
                return override
        version_rel = c.version_file(key)
        if version_rel is None:
            # as for the supplier, an override that fails to load counts only when there is no version file
            return override
        return self._check_source(c, _FileRef(version_rel, override=False), current)

    def _supplier_states(
        self,
        c: PatchCollection,
        key: PatchKey,
        result: _FileResult,
        current: _Input,
        loaded_root: etree._Element,
        others: Sequence[PatchCollection],
    ) -> list[PatchState]:
        """The supplier's states, its security unit's with the outcome of its file's checks, then ``exposed`` when
        they fail. Each names the shadowed collections."""
        states = result.states
        source = self._check_source(c, result.source, current) if result.source else None
        failed = source.run_checks(loaded_root) if source is not None else None
        if source is not None and failed is not None:
            states = _with_checks(states, failed, source.unreadable, partial(self._exposed_state, key, source))
        if others:
            shadowed = [_ref(other) for other in others]
            states = [s.model_copy(update={"shadowed": list(shadowed)}) for s in states]
        return states

    def _shadowed_states(
        self,
        others: Sequence[PatchCollection],
        supplier: PatchCollection,
        key: PatchKey,
        changeset: str | None,
        current: _Input,
        loaded_root: etree._Element,
        *,
        supplier_reported: bool,
    ) -> list[PatchState]:
        """``exposed`` for each shadowed file whose checks fail; when the supplier reported nothing, also a
        ``shadowed`` state for each shadowed file that loads, so the tool shows its patch files."""
        states: list[PatchState] = []
        for c in others:
            source = self._shadowed_source(c, key, changeset, current)
            if source is None:
                continue
            failed = source.run_checks(loaded_root)
            if not supplier_reported and source.patch is not None:
                states.append(self._shadowed_state(key, source, supplier, failed))
            if failed:
                states.append(self._exposed_state(key, source, failed, shadowed_by=supplier))
        return states

    def _exposed_state(
        self, key: PatchKey, source: _CheckSource, failed: list[str], shadowed_by: PatchCollection | None = None
    ) -> PatchState:
        return _exposed_state(
            key,
            _ref(source.collection),
            source.rel,
            source.digest,
            source.patch,
            failed,
            source.unreadable,
            shadowed_by=shadowed_by,
        )

    def _shadowed_state(
        self, key: PatchKey, source: _CheckSource, supplier: PatchCollection, failed: list[str] | None
    ) -> PatchState:
        patch = source.patch
        assert patch is not None
        kinds = [kind for kind in CHANGE_KINDS if patch.ops_of_kind(kind)]
        if patch.advisory_kind is not None:
            kinds.append(patch.advisory_kind)
        kind = SECURITY if SECURITY in kinds else kinds[0]
        return _state(
            key,
            _ref(source.collection),
            source.rel,
            source.digest,
            patch,
            kind,
            SHADOWED,
            detail=f"{_collection_label(supplier)} supplies this tool's patches and has no usable file for it",
            **_checks_fields(failed, source.unreadable),
        )

    def warn_exposed(self, info: ToolPatchInfo) -> None:
        """The warning :meth:`apply_patches` logs for an exposed tool, for a tool whose states were recorded
        elsewhere (a tool source store's index), sharing its once per tool and exposure in this process."""
        exposed = [state for state in info.states if state.state == EXPOSED]
        if exposed and info.key is not None:
            self._warn_exposed(info.key, exposed)

    def _warn_exposed(self, key: PatchKey, exposed: Sequence[PatchState]) -> None:
        """One warning per tool and exposure in this process, however often the tool loads."""
        files = tuple((s.collection.name, s.collection.version, s.path, tuple(s.failed_checks)) for s in exposed)
        with self._warned_lock:
            if (key_string(key), files) in self._warned_exposures:
                return
            self._warned_exposures.add((key_string(key), files))
        log.warning(
            "tool patches: %s is exposed: %s",
            key_string(key),
            "; ".join(
                f"{_collection_label(s.collection)} {s.path} fails "
                + ", ".join(f'"{reason}"' for reason in s.failed_checks)
                for s in exposed
            ),
        )


def _ref(c: PatchCollection) -> CollectionRef:
    return CollectionRef(name=c.name, version=c.version)


def _collection_label(c: PatchCollection | CollectionRef) -> str:
    return f"{c.name} {c.version}"


def _files_for(c: PatchCollection, key: PatchKey, changeset: str | None) -> list[str]:
    """A collection's files that can serve key at changeset: its override for the changeset, then its version file."""
    return [rel for rel in (c.override_for(key, changeset), c.version_file(key)) if rel is not None]


def _checks_fields(failed: list[str] | None, unreadable: Sequence[str]) -> dict[str, Any]:
    """The PatchState fields giving a file's checks outcome, from its failing checks' reasons (None for a file without
    checks, which gets none) and the labels of its checks this Galaxy can't read.

    A failing check makes it ``failed``, whatever the file holds besides; else a check Galaxy can't read leaves it
    ``unreadable``, since that check didn't run; else it is ``passed``.
    """
    if failed is None:
        return {}
    outcome: ChecksOutcome = "failed" if failed else "unreadable" if unreadable else "passed"
    return {"checks": outcome, "failed_checks": list(failed), "unreadable_checks": list(unreadable)}


def _override_usable(states: Sequence[PatchState]) -> bool:
    """An override stands unless its security unit (or, without one, its compat unit) mismatched.

    A python2to3 mismatch never decides: the tool renders as before through Galaxy's runtime path.
    """
    mismatched = {s.kind for s in states if s.state == MISMATCH and s.kind != PYTHON2TO3}
    if SECURITY in {s.kind for s in states}:
        return SECURITY not in mismatched
    return not mismatched


def _log_state(state: PatchState) -> None:
    where = f"{state.collection.name}:{state.path}"
    if state.state == APPLIED and state.advisory is not None:
        # The ops applied, but the file's advisory describes what they leave.
        log.warning(
            "tool patches: %s %s patch applied from %s, advisory %s still open",
            state.key,
            state.kind,
            where,
            state.advisory.code,
        )
    elif state.state == APPLIED:
        log.info("tool patches: %s %s patch applied from %s", state.key, state.kind, where)
    elif state.state == MISMATCH:
        log.warning("tool patches: %s %s patch mismatch from %s: %s", state.key, state.kind, where, state.detail)
    elif state.state == ADVISORY:
        code = state.advisory.code if state.advisory else None
        log.warning("tool patches: %s %s advisory %s from %s", state.key, state.kind, code, where)
    else:
        log.debug("tool patches: %s %s %s from %s", state.key, state.kind, state.state, where)


def load_tool_patch_database(
    paths: Sequence[str],
    reproducibility: ReproducibilityLevel = "ordinary_inputs",
    dependency_changes: bool = True,
    galaxy_series: str | None = None,
) -> ToolPatchDatabase:
    """Load collections in order; ``builtin`` names the collection shipped with this package.

    The order decides which collection supplies a tool's patch: the first with a file for the tool's key.
    """
    policy = PatchPolicy.model_validate({"reproducibility": reproducibility, "dependency_changes": dependency_changes})
    collections = []
    for path in paths:
        directory = BUILTIN_COLLECTION_DIR if path == BUILTIN else path
        try:
            collection = PatchCollection(directory)
        except CollectionError as e:
            log.error("tool patches: skipping collection %s: %s", path, e)
            continue
        log.info("tool patches: loaded collection %s %s from %s", collection.name, collection.version, directory)
        collections.append(collection)
    return ToolPatchDatabase(collections, policy=policy, galaxy_series=galaxy_series)
