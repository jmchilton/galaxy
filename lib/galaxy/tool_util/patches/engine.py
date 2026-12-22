"""Classify and apply patch ops on a macro-expanded tool tree."""

import copy
import logging
from dataclasses import (
    dataclass,
    field,
    replace,
)
from itertools import islice
from typing import (
    Any,
    Callable,
    cast,
    Final,
    Iterator,
    List,
    Literal,
    NamedTuple,
    Optional,
    Sequence,
    Tuple,
)

from lxml import etree
from typing_extensions import assert_never

from galaxy.tool_util.parameters.factory import input_models_for_tool_source
from galaxy.tool_util.parser.xml import (
    XmlPagesSource,
    XmlToolSource,
)
from galaxy.util import ElementTree
from .model import (
    _StrEnum,
    AddElement,
    CHANGE_KINDS,
    ChangeKind,
    OpBody,
    PatchFile,
    PatchOp,
    RemoveElement,
    ReplaceElement,
    ReplaceText,
)
from .xmlutil import (
    canon,
    canon_fragment,
    element_children,
    find,
    parse_fragment,
    remove_keeping_tail,
    SINGLETON_TAGS,
)

log = logging.getLogger(__name__)

Classification = Literal["pre", "post", "neither"]
UnitStateName = Literal["applied", "already_applied", "mismatch"]

PRE: Final = "pre"
POST: Final = "post"
NEITHER: Final = "neither"
APPLIED: Final = "applied"
ALREADY_APPLIED: Final = "already_applied"
MISMATCH: Final = "mismatch"
SKIPPED: Final = "skipped"
PARAMETER_MODEL_CHANGED = "parameter model changed"


def _spans(text: str, needle: str) -> List[Tuple[int, int]]:
    out = []
    i = text.find(needle)
    while i >= 0:
        out.append((i, i + len(needle)))
        i = text.find(needle, i + len(needle))
    return out


def _outside(text: str, old: str, new: str) -> int:
    """Occurrences of old not contained in an occurrence of new."""
    news = _spans(text, new)
    return sum(1 for a, b in _spans(text, old) if not any(x <= a and b <= y for x, y in news))


def _position_index(parent: etree._Element, position: str) -> Optional[int]:
    """Insertion index for position, or None unless the anchor is exactly one direct child."""
    children = list(parent)
    if position == "first":
        return 0
    if position == "last":
        return len(children)
    side, _, child_path = position.partition(":")
    hits = [c for c in parent.findall(child_path) if c.getparent() is parent]
    if len(hits) != 1:
        return None
    i = children.index(hits[0])
    return i if side == "before" else i + 1


def _canon_matches(root: etree._Element, path: str, fragment: str) -> List[etree._Element]:
    c_fragment = canon_fragment(fragment)
    return [c for c in find(root, path) if canon(c) == c_fragment]


def _classify_replace_text(root: etree._Element, body: ReplaceText) -> Classification:
    texts = [e.text or "" for e in find(root, body.path)]
    if not texts:
        return NEITHER
    n = body.occurrences
    if sum(t.count(body.new) for t in texts) == n and not any(_outside(t, body.old, body.new) for t in texts):
        return POST
    if sum(t.count(body.old) for t in texts) == n:
        return PRE
    return NEITHER


def _classify_replace_element(root: etree._Element, body: ReplaceElement) -> Classification:
    candidates = find(root, body.path)
    if any(c is root for c in candidates):
        return NEITHER
    c_old, c_new = canon_fragment(body.old), canon_fragment(body.new)
    keyed = [(c, canon(c)) for c in candidates]
    news = [c for c, k in keyed if k == c_new]
    olds = [c for c, k in keyed if k == c_old]
    olds_outside = [c for c in olds if not any(a in news for a in c.iterancestors())]
    if len(news) == body.occurrences and not olds_outside:
        return POST
    if len(olds) == body.occurrences:
        return PRE
    return NEITHER


def _classify_add_element(root: etree._Element, body: AddElement) -> Classification:
    parents = find(root, body.parent)
    if len(parents) != body.occurrences:
        return NEITHER
    c_new = canon_fragment(body.new)
    has = [any(canon(ch) == c_new for ch in element_children(p)) for p in parents]
    if all(has):
        return POST
    if any(has):
        return NEITHER
    tag = parse_fragment(body.new).tag
    for p in parents:
        if tag in SINGLETON_TAGS and any(ch.tag == tag for ch in element_children(p)):
            return NEITHER
        if _position_index(p, body.position) is None:
            return NEITHER
    return PRE


def _classify_remove_element(root: etree._Element, body: RemoveElement) -> Classification:
    """POST only when ``path`` selects nothing; PRE when ``occurrences`` of what it selects equal ``old``.

    Any other selection is NEITHER: the tool root, or elements fewer or more of which than ``occurrences`` equal
    ``old``, such as an edited copy of the element (``<add value=";" preset="x"/>`` for ``<add value=";"/>``). So
    ``path`` must select only the elements to remove: one that also selects another element classifies as PRE, but
    once applied it still selects that element, so the op is not idempotent and its unit mismatches. A path that
    selects nothing reads as removed, even when it never matched the tool.
    """
    candidates = find(root, body.path)
    if any(c is root for c in candidates):
        return NEITHER
    if not candidates:
        return POST
    olds = _canon_matches(root, body.path, body.old)
    return PRE if len(olds) == body.occurrences else NEITHER


def classify(root: etree._Element, body: OpBody) -> Classification:
    """PRE, POST or NEITHER for one op; the post-image is checked first."""
    if isinstance(body, ReplaceText):
        return _classify_replace_text(root, body)
    if isinstance(body, ReplaceElement):
        return _classify_replace_element(root, body)
    if isinstance(body, AddElement):
        return _classify_add_element(root, body)
    if isinstance(body, RemoveElement):
        return _classify_remove_element(root, body)
    assert_never(body)


def _apply_replace_text(root: etree._Element, body: ReplaceText) -> None:
    for e in find(root, body.path):
        if e.text:
            e.text = e.text.replace(body.old, body.new)


def _apply_replace_element(root: etree._Element, body: ReplaceElement) -> None:
    for e in _canon_matches(root, body.path, body.old):
        new = parse_fragment(body.new)
        new.tail = e.tail
        parent = e.getparent()
        assert parent is not None
        parent.replace(e, new)


def _apply_add_element(root: etree._Element, body: AddElement) -> None:
    for p in find(root, body.parent):
        new = parse_fragment(body.new)
        i = _position_index(p, body.position)
        assert i is not None
        children = list(p)
        ref = children[i - 1] if i > 0 else None
        indent = (ref.tail if ref is not None else p.text) if children else None
        # Reuse the sibling indentation only; never duplicate real text.
        new.tail = indent if indent and not indent.strip() else None
        p.insert(i, new)


def _apply_remove_element(root: etree._Element, body: RemoveElement) -> None:
    for e in _canon_matches(root, body.path, body.old):
        remove_keeping_tail(e)


def apply_op(root: etree._Element, body: OpBody) -> None:
    """Apply one op in place; callers classify it as PRE first."""
    if isinstance(body, ReplaceText):
        _apply_replace_text(root, body)
    elif isinstance(body, ReplaceElement):
        _apply_replace_element(root, body)
    elif isinstance(body, AddElement):
        _apply_add_element(root, body)
    elif isinstance(body, RemoveElement):
        _apply_remove_element(root, body)
    else:
        assert_never(body)


def _apply_if_pre(root: etree._Element, body: OpBody) -> Classification:
    """Classify one op on ``root`` and, when it classifies as PRE, apply it in place: the classification."""
    classification = classify(root, body)
    if classification == PRE:
        apply_op(root, body)
    return classification


def selector_counts(root: etree._Element, bodies: Sequence[OpBody]) -> List[int]:
    return [len(find(root, body.selector)) for body in bodies]


def _element_path(element: etree._Element) -> str:
    return element.getroottree().getpath(element)


@dataclass(frozen=True)
class OpApplication:
    """One op as :func:`classify_and_apply` met it."""

    # its classification on the tree the ops before it left
    classification: Classification
    # the elements its selector matched there, by their paths in that tree as lxml's getpath writes them
    # (/tool/inputs/param[2]), in document order
    matched: Tuple[str, ...]
    # how many elements its selector matched once it applied; None when it didn't apply
    matched_after: Optional[int] = None

    @property
    def applied(self) -> bool:
        """Whether the op applied: it classified as pre."""
        return self.classification == PRE


@dataclass(frozen=True)
class OpsApplication:
    """What :func:`classify_and_apply` made of a sequence of ops."""

    # the tool once every op that classified as pre applied; a copy of the tree given, even when no op applied
    tree: ElementTree
    # each op, in the order given
    ops: Tuple[OpApplication, ...]


def classify_and_apply(tree: ElementTree, bodies: Sequence[OpBody]) -> OpsApplication:
    """Classify each op in turn and apply the ones that classify as pre, without the unit rules.

    Each op is classified on the tree the ops before it left, and applied there when it classifies as pre, with the
    code a unit applies its ops with (:func:`evaluate_unit`); an op that classifies as post or neither is passed
    over. Nothing is refused: the patched tree comes back even when an op didn't apply, isn't idempotent, changed
    what a selector matches, undid an earlier op or changed the parameter model, so there are no mismatch states.
    For tools that draft ops and want the tree they give; :func:`evaluate_unit` and :func:`evaluate_ops` say whether
    Galaxy would take them.

    ``tree`` is never changed. Pass a :class:`PatchOp`'s ``body``.
    """
    work = copy.deepcopy(tree)
    root = work.getroot()
    applications = []
    for body in bodies:
        matched = tuple(_element_path(e) for e in find(root, body.selector))
        classification = _apply_if_pre(root, body)
        after = len(find(root, body.selector)) if classification == PRE else None
        applications.append(OpApplication(classification, matched, after))
    return OpsApplication(work, tuple(applications))


# Model fields a patch may change: what the tool form shows (help, label), what a boolean puts on the command line
# (truevalue, falsevalue) and the formats of data inputs (extensions). A conditional whose whens no longer match its
# boolean's truevalue or falsevalue still differs, in its whens' discriminators.
_IGNORED_KEYS = frozenset({"help", "label", "truevalue", "falsevalue", "extensions"})


def _without_ignored_keys(model: Any) -> Any:
    if isinstance(model, dict):
        return {key: _without_ignored_keys(value) for key, value in model.items() if key not in _IGNORED_KEYS}
    if isinstance(model, list):
        return [_without_ignored_keys(value) for value in model]
    return model


def _parameter_model(tree: ElementTree) -> Any:
    """Parameter model with validators, sanitizers and the fields in ``_IGNORED_KEYS`` stripped."""
    root = copy.deepcopy(tree.getroot())
    for el in list(root.iter("validator", "sanitizer")):
        parent = el.getparent()
        if parent is not None:
            parent.remove(el)
    for el in root.iter("options"):
        if "sanitize" in el.attrib:
            del el.attrib["sanitize"]
    source = XmlToolSource(cast(ElementTree, etree.ElementTree(root)))
    return _without_ignored_keys(input_models_for_tool_source(source).model_dump(mode="json"))


def _same_model(before: Any, after: Any) -> bool:
    """Equal, except options unknown before (None, e.g. from_file) may be filled in after."""
    if isinstance(before, dict) and isinstance(after, dict):
        if before.keys() != after.keys():
            return False
        return all((key == "options" and before[key] is None) or _same_model(before[key], after[key]) for key in before)
    if isinstance(before, list) and isinstance(after, list):
        return len(before) == len(after) and all(_same_model(b, a) for b, a in zip(before, after))
    return bool(before == after)


def _model_source(tree: ElementTree) -> Tuple[Optional[str], Optional[bytes]]:
    """What :func:`input_models_for_tool_source` reads: the root profile and the pages' ``<inputs>``."""
    root = tree.getroot()
    inputs = XmlPagesSource(root).input_elem
    return root.get("profile"), etree.tostring(inputs, with_tail=False) if inputs is not None else None


class ParameterModelComparison(_StrEnum):
    """How a patched tool's parameter model compares with the unpatched tool's (:func:`compare_parameter_models`)."""

    SAME = "same"
    CHANGED = "changed"
    # the unpatched tool's parameter model can't be built, so there is nothing to compare with
    UNKNOWN = "unknown"


def compare_parameter_models(before: ElementTree, after: ElementTree) -> ParameterModelComparison:
    """Compare the parameter models of the unpatched tool ``before`` and the patched tool ``after`` as Galaxy does.

    The models leave out validators and sanitizers (and ``<options sanitize>``), help and labels (of parameters,
    sections and options), a boolean's ``truevalue`` and ``falsevalue`` and the formats of data inputs, and options
    unknown before (such as ``from_file`` ones) may be filled in after. A tool whose profile and ``<inputs>`` are
    unchanged has the same model, without building either; otherwise both are built: ``unknown`` when the unpatched
    one can't be built, ``changed`` when only the patched one can't.
    """
    if _model_source(before) == _model_source(after):
        return ParameterModelComparison.SAME
    try:
        pre = _parameter_model(before)
    except Exception as e:
        log.debug("parameter model unavailable for the unpatched tool, not checking it: %s", e)
        return ParameterModelComparison.UNKNOWN
    try:
        post = _parameter_model(after)
    except Exception:
        return ParameterModelComparison.CHANGED
    return ParameterModelComparison.SAME if _same_model(pre, post) else ParameterModelComparison.CHANGED


def parameter_model_changed(before: ElementTree, after: ElementTree) -> bool:
    """Whether a patch changes the tool's parameter model, which makes its unit a mismatch.

    :func:`compare_parameter_models` gives ``changed``; ``unknown`` (no model for the unpatched tool) reads as
    unchanged.
    """
    return compare_parameter_models(before, after) is ParameterModelComparison.CHANGED


class MismatchReason(_StrEnum):
    """Why a unit of ops is a mismatch (:class:`UnitMismatch`)."""

    # on the unpatched tool, an op classifies as neither pre nor post, or the unit's ops are partly applied
    OP_DOES_NOT_APPLY = "op_does_not_apply"
    # an op no longer applies once the unit's earlier ops have
    NO_LONGER_APPLIES = "no_longer_applies"
    # once the unit applied, an op doesn't read as applied (such as a remove_element op whose path still selects an
    # element it didn't remove: a broad path, or a positional one that selects the next sibling); a remove_element
    # op's detail also says how many elements its path still selects
    NOT_IDEMPOTENT = "not_idempotent"
    # once the unit applied, an op's selector matches another number of elements than it should
    SELECTOR_COUNT_CHANGED = "selector_count_changed"
    # the unit changes the tool's parameter model
    PARAMETER_MODEL_CHANGED = "parameter_model_changed"
    # the installed script the file's script_sha256 names can't be confirmed (every unit of the file mismatches)
    SCRIPT_GUARD = "script_guard"
    # once the unit applied, an op of an earlier unit of the file no longer reads as applied (its change was taken
    # out or altered, or its new text was copied elsewhere); what the earlier op's selector matches may change, but
    # an earlier remove_element op reads as applied only while its path selects nothing
    UNDOES_EARLIER_UNIT = "undoes_earlier_unit"


@dataclass(frozen=True)
class UnitMismatch:
    """Why a unit is a mismatch, as data: :class:`UnitResult` ``detail`` says the same in words. For a not_idempotent
    remove_element op, ``detail`` also says how many elements its path still selects once the unit applied; no field
    here holds that count.

    ``op_index`` only ever names an op of the unit that mismatched, so ``UnitEvaluation.ops[op_index]`` is that op's
    index in the file's ops. undoes_earlier_unit is also about an op of another unit: ``earlier_unit`` and
    ``earlier_op_index`` name that earlier op, and ``op_index`` the op of this unit that undid it.
    """

    reason: MismatchReason
    # the op of this unit it is about, as an index into the unit's ops (op_does_not_apply, no_longer_applies,
    # not_idempotent, selector_count_changed, undoes_earlier_unit); None when it is about the unit as a whole
    # (parameter_model_changed, script_guard).
    # undoes_earlier_unit: the op after which the earlier op stops reading as applied and stays that way to the end
    # of the unit; when the unit's ops take the earlier change out, put it back and take it out again, the last op
    # that takes it out. Found by applying the unit's ops one at a time to a copy of the tree it was evaluated on,
    # only for a unit that undoes an earlier one. Never None for the units of evaluate_patch_file, evaluate_ops or a
    # ToolPatchDatabase load: their earlier units are the units taken into the tool or already applied, whose ops
    # all read as applied on the tree a later unit starts from, so some op of that unit stops the earlier op reading
    # as applied. None only when evaluate_unit is given an earlier op that reads as applied neither on its tree nor
    # after any of the unit's ops
    op_index: Optional[int] = None
    # op_does_not_apply: each op's classification on the unpatched tool, in the unit's order.
    # undoes_earlier_unit: each op of the earlier unit classified on the tree this unit would leave
    classifications: Tuple[Classification, ...] = ()
    # selector_count_changed: the elements the op's selector matched before and after the unit applied; None for
    # every other reason
    matched_before: Optional[int] = None
    matched_after: Optional[int] = None
    # undoes_earlier_unit: the earlier unit's name; in a patch file, its kind (python2to3, security or compat),
    # which names one unit of the file (FileEvaluation.units)
    earlier_unit: Optional[str] = None
    # undoes_earlier_unit: the earlier op this unit doesn't leave in place, as an index into the ops of the unit
    # ``earlier_unit`` names. A unit that undoes several earlier ops has a mismatch for each, in the order of the
    # earlier units and their ops, each with the op of this unit that undid it
    earlier_op_index: Optional[int] = None

    @property
    def classification(self) -> Optional[Classification]:
        """op_does_not_apply: the classification of the op ``op_index`` names; undoes_earlier_unit: that of the
        earlier op ``earlier_op_index`` names, on the tree this unit would leave; None otherwise."""
        index = self.earlier_op_index if self.reason is MismatchReason.UNDOES_EARLIER_UNIT else self.op_index
        if index is None or not self.classifications:
            return None
        return self.classifications[index]


@dataclass(frozen=True)
class UnitResult:
    """The outcome of one unit of ops on a tool (:func:`evaluate_unit`).

    Frozen, like the other result types; it hashes (``tree`` by identity), so a :class:`UnitEvaluation` holding it
    does too. ``tree`` itself is an lxml tree and can still be changed: copy it before changing it.
    """

    state: UnitStateName
    # the patched tree, when the unit applied
    tree: Optional[ElementTree] = None
    # a mismatch, in words (as logged and shown in patch states)
    detail: Optional[str] = None
    # a mismatch, as data: the first rule the unit breaks, which ``detail`` describes
    mismatch: Optional[UnitMismatch] = None
    # how the unit changes the tool's parameter model (compare_parameter_models on the tree the unit was evaluated on
    # and the tree it leaves): same or unknown when the unit applied, changed for a parameter_model_changed mismatch;
    # None when the comparison didn't run (already applied, the unit's ops didn't all apply, or another rule made the
    # unit a mismatch first and evaluate_unit wasn't asked for every rule)
    parameter_model: Optional[ParameterModelComparison] = None
    # a mismatch: every rule the unit breaks, in the order they are checked, ``mismatch`` first. Only ``mismatch``
    # unless evaluate_unit was asked for every rule (evaluate_patch_file asks by default)
    mismatches: Tuple[UnitMismatch, ...] = ()


def _misfit(classes: Sequence[Classification]) -> int:
    """The op a mismatch on the unpatched tool is about: the first that classifies as neither, else the first
    already applied (the unit is partly applied)."""
    for i, c in enumerate(classes):
        if c == NEITHER:
            return i
    return next(i for i, c in enumerate(classes) if c != PRE)


class EarlierUnit(NamedTuple):
    """A unit of the same file whose change is in the tree (applied or already applied) when a later unit runs."""

    name: str
    bodies: Tuple[OpBody, ...]


def _undone(root: etree._Element, earlier: Sequence[EarlierUnit]) -> Iterator[Tuple[OpBody, UnitMismatch]]:
    """The earlier ops whose change ``root`` no longer holds, in order, each with its mismatch (without ``op_index``):
    each must still classify as POST.

    How many elements an earlier op's selector matches may change: a later unit may add or remove elements the
    selector also matches, as long as the earlier op still reads as applied. A remove_element op reads as applied
    only while its path selects nothing, so a later unit may not add an element its path selects.
    """
    for unit in earlier:
        classes: Optional[Tuple[Classification, ...]] = None
        for i, body in enumerate(unit.bodies):
            classification = classify(root, body)
            if classification == POST:
                continue
            if classes is None:
                classes = tuple(classify(root, b) for b in unit.bodies)
            yield body, UnitMismatch(
                MismatchReason.UNDOES_EARLIER_UNIT,
                classifications=classes,
                earlier_unit=unit.name,
                earlier_op_index=i,
            )


def _undoing_ops(tree: ElementTree, bodies: Sequence[OpBody], undone: Sequence[OpBody]) -> List[Optional[int]]:
    """For each earlier op in ``undone``, the op of ``bodies`` that undid it: the last op after which it no longer
    reads as applied, having read as applied before that op.

    The ops are applied one at a time, as :func:`evaluate_unit` applies them, to a copy of ``tree``, the tree the
    unit is evaluated on (which holds every earlier change). None when the earlier op never reads as applied while
    the unit's ops apply.
    """
    work = copy.deepcopy(tree)
    root = work.getroot()
    held = [classify(root, body) == POST for body in undone]
    undoing: List[Optional[int]] = [None] * len(undone)
    for i, body in enumerate(bodies):
        _apply_if_pre(root, body)
        for j, earlier_body in enumerate(undone):
            holds = classify(root, earlier_body) == POST
            if held[j] and not holds:
                undoing[j] = i
            held[j] = holds
    return undoing


def _with_undoing_ops(
    tree: ElementTree, bodies: Sequence[OpBody], undone: Sequence[Tuple[OpBody, UnitMismatch]]
) -> List[UnitMismatch]:
    """The mismatches of ``undone`` (:func:`_undone`) with ``op_index`` set to the op of ``bodies`` that undid each."""
    undoing = _undoing_ops(tree, bodies, [body for body, _ in undone])
    return [replace(mismatch, op_index=i) for (_, mismatch), i in zip(undone, undoing)]


def _undone_text(mismatch: UnitMismatch) -> str:
    return (
        f"undoes the earlier {mismatch.earlier_unit} unit's op {mismatch.earlier_op_index}: {mismatch.classification}"
    )


def _not_idempotent_detail(root: etree._Element, i: int, body: OpBody) -> str:
    """The detail for op ``i`` not classifying as POST on ``root``, the tree its unit was applied to.

    A remove_element op reads as applied only while its path selects nothing, so here its path still selects at least
    one element and the detail says how many: a path broader than the elements it removes, a positional one that
    selects their next sibling once they are gone, or one selecting an element a later op of the unit adds.
    """
    detail = f"op {i} is not idempotent"
    if isinstance(body, RemoveElement):
        return f"{detail}: its path still selects {len(find(root, body.path))} element(s) once applied"
    return detail


def evaluate_unit(
    tree: ElementTree, bodies: Sequence[OpBody], earlier: Sequence[EarlierUnit] = (), *, every_rule: bool = False
) -> UnitResult:
    """Evaluate one atomic unit of ops; the input tree is never mutated.

    ``earlier`` are the file's units whose change ``tree`` holds; a unit mismatches when, once applied, one of their
    ops no longer classifies as POST. How many elements their selectors match may change, but a remove_element op
    reads as applied only while its path selects nothing. Only then are the unit's ops applied once more, one at a
    time, to find the op that undid each earlier op (``UnitMismatch.op_index``). An earlier op that reads as applied
    neither on ``tree`` nor after any of the unit's ops, which ``earlier`` shouldn't hold, mismatches with ``op_index``
    None.

    The rules are checked in turn, and the first one broken decides the unit (its ``detail`` and ``mismatch``). With
    ``every_rule``, the rest are checked too and ``mismatches`` lists every rule broken: each op that isn't
    idempotent, each selector count that changed, each earlier op undone, and the parameter model. A unit whose ops
    don't all apply (op_does_not_apply, no_longer_applies) has no patched tree to check those on, so that mismatch
    stands alone either way.
    """
    root = tree.getroot()
    classes = [classify(root, body) for body in bodies]
    if all(c == POST for c in classes):
        return UnitResult(ALREADY_APPLIED)
    if any(c != PRE for c in classes):
        misfit = UnitMismatch(
            MismatchReason.OP_DOES_NOT_APPLY, op_index=_misfit(classes), classifications=tuple(classes)
        )
        detail = ", ".join(f"op {i}: {c}" for i, c in enumerate(classes))
        return UnitResult(MISMATCH, detail=detail, mismatch=misfit, mismatches=(misfit,))
    work = copy.deepcopy(tree)
    work_root = work.getroot()
    for i, body in enumerate(bodies):
        if _apply_if_pre(work_root, body) != PRE:
            stale = UnitMismatch(MismatchReason.NO_LONGER_APPLIES, op_index=i)
            detail = f"op {i} no longer applies after the earlier ops"
            return UnitResult(MISMATCH, detail=detail, mismatch=stale, mismatches=(stale,))
    # (detail, mismatch) of each rule broken; without every_rule, checking stops at the first
    broken: List[Tuple[str, UnitMismatch]] = []

    def done() -> bool:
        return bool(broken) and not every_rule

    for i, body in enumerate(bodies):
        if classify(work_root, body) != POST:
            broken.append(
                (_not_idempotent_detail(work_root, i, body), UnitMismatch(MismatchReason.NOT_IDEMPOTENT, op_index=i))
            )
            if done():
                break
    if not done():
        before = selector_counts(root, bodies)
        after = selector_counts(work_root, bodies)
        for i, body in enumerate(bodies):
            # an idempotent removal selects nothing after, so this catches a path that also selected elements
            # inside the removed ones
            expected = before[i] - body.occurrences if isinstance(body, RemoveElement) else before[i]
            if after[i] != expected:
                count = UnitMismatch(
                    MismatchReason.SELECTOR_COUNT_CHANGED, op_index=i, matched_before=before[i], matched_after=after[i]
                )
                broken.append((f"op {i} selector matched {before[i]} elements before and {after[i]} after", count))
                if done():
                    break
    if not done():
        # without every_rule, the first earlier op undone only; which op undid it is worked out only for those
        undone = list(islice(_undone(work_root, earlier), None if every_rule else 1))
        if undone:
            for mismatch in _with_undoing_ops(tree, bodies, undone):
                broken.append((_undone_text(mismatch), mismatch))
    comparison = None
    if not done():
        comparison = compare_parameter_models(tree, work)
        if comparison is ParameterModelComparison.CHANGED:
            broken.append((PARAMETER_MODEL_CHANGED, UnitMismatch(MismatchReason.PARAMETER_MODEL_CHANGED)))
    if broken:
        detail, mismatch = broken[0]
        return UnitResult(
            MISMATCH,
            detail=detail,
            mismatch=mismatch,
            parameter_model=comparison,
            mismatches=tuple(m for _, m in broken),
        )
    return UnitResult(APPLIED, tree=work, parameter_model=comparison)


def _series(value: str) -> Tuple[int, int]:
    major, minor = value.split(".")
    return int(major), int(minor)


def series_satisfied(needed_from: Optional[str], galaxy_series: Optional[str]) -> bool:
    """None for galaxy_series evaluates every op."""
    return galaxy_series is None or needed_from is None or _series(galaxy_series) >= _series(needed_from)


@dataclass
class PatchUnit:
    kind: ChangeKind
    ops: List[PatchOp] = field(default_factory=list)
    # the ops' indexes into the ops the unit was planned from
    indexes: Tuple[int, ...] = ()

    @property
    def skipped(self) -> bool:
        """Every op of this kind was gated out by needed_from."""
        return not self.ops


def plan_op_units(
    ops: Sequence[PatchOp],
    op_kind: Callable[[PatchOp], ChangeKind],
    op_needed_from: Callable[[PatchOp], Optional[str]],
    galaxy_series: Optional[str],
) -> List[PatchUnit]:
    """python2to3 ops, then security ops, then compat ops (CHANGE_KINDS order), a unit for each kind an op has; ops
    gated out by needed_from are dropped (a unit left without ops is skipped)."""
    units = []
    for kind in CHANGE_KINDS:
        of_kind = [(i, op) for i, op in enumerate(ops) if op_kind(op) == kind]
        if not of_kind:
            continue
        active = [(i, op) for i, op in of_kind if series_satisfied(op_needed_from(op), galaxy_series)]
        units.append(PatchUnit(kind=kind, ops=[op for _, op in active], indexes=tuple(i for i, _ in active)))
    return units


def plan_units(patch_file: PatchFile, galaxy_series: Optional[str]) -> List[PatchUnit]:
    """A patch file's units (:func:`plan_op_units`), each op of the kind the file gives it."""
    return plan_op_units(patch_file.ops or [], patch_file.op_kind, patch_file.op_needed_from, galaxy_series)
