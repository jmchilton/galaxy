"""A patch file's checks, evaluated on the tool as Galaxy finally loads it (macro-expanded, after patching).

Selectors have the ops' semantics (``.`` selects the root; a check's path is never ''); a check reads each selected
element's own text (lxml ``.text``, no text reading as ''), and searches it with the check's pattern, compiled when
the file was validated. A check with a pattern reads elements below the root, whose own text is only white space. A
check without a pattern only asks whether its path selects an element: an ``absent`` one fails when it selects any, a
``present`` one passes when it selects one that isn't negated. A check this Galaxy can't read (from a later format)
doesn't run; its file's states report it (``unreadable_checks``), and each process warns once about the file.
"""

import logging
import threading
from dataclasses import (
    dataclass,
    field,
)
from typing import (
    cast,
    Iterator,
    List,
    Match,
    Optional,
    Sequence,
    Set,
    Tuple,
)

from lxml import etree

from galaxy.util import asbool
from .model import (
    AbsentCheck,
    PatchCheck,
    PresentCheck,
)
from .xmlutil import find

log = logging.getLogger(__name__)

# (path, within, error) of the checks already reported as unevaluable in this process
_unevaluable: Set[Tuple[str, Optional[str], str]] = set()
_unevaluable_lock = threading.Lock()
# (collection, path, labels) of the files whose checks this Galaxy can't read already reported in this process
_unreadable: Set[Tuple[str, str, Tuple[str, ...]]] = set()
_unreadable_lock = threading.Lock()


def is_negated(element: etree._Element) -> bool:
    """The negate rule: a ``present`` check doesn't count an element Galaxy reads as negated (an ``absent`` check
    counts every element it selects).

    A negated validator inverts what it accepts, so its text no longer means what the check looks for. The element's
    ``negate`` attribute is read as Galaxy reads a validator's (``galaxy.util.asbool``: trimmed, any case, one of
    true, yes, on, y, t, 1). Any other value, or no attribute, is not negated.
    """
    value = element.get("negate")
    if value is None:
        return False
    try:
        return asbool(value)
    except ValueError:
        return False


def _text(element: etree._Element) -> str:
    return element.text or ""


# an element a check counts, with what its pattern matched there (None for a check without a pattern)
_Counted = Tuple[etree._Element, Optional[Match[str]]]


def _absent_hits(root: etree._Element, check: AbsentCheck) -> Iterator[_Counted]:
    """The elements that make an ``absent`` check fail, lazily, in document order."""
    pattern = check.compiled
    for element in find(root, check.path):
        if pattern is None:
            yield element, None
            continue
        match = pattern.search(_text(element))
        if match:
            yield element, match


def _present_hits(base: etree._Element, check: PresentCheck) -> Iterator[_Counted]:
    """The elements under ``base`` that make a ``present`` check pass there, lazily, in document order."""
    pattern = check.compiled
    for element in find(base, check.path):
        if is_negated(element):
            continue
        if pattern is None:
            yield element, None
            continue
        match = pattern.search(_text(element))
        if match:
            yield element, match


def check_passes(root: etree._Element, check: PatchCheck) -> bool:
    """Whether ``check`` passes on the tool whose root element is ``root``.

    Reads as :func:`evaluate_check`, but stops at the first element that decides the outcome. Raises what lxml
    raises for a selector it can't evaluate on this tool; :func:`failed_checks` counts such a check as failing.
    """
    body = check.body
    if isinstance(body, AbsentCheck):
        return next(_absent_hits(root, body), None) is None
    if body.within is None:
        return next(_present_hits(root, body), None) is not None
    return all(next(_present_hits(site, body), None) is not None for site in find(root, body.within))


# how much of an element's text a CheckHit keeps
CHECK_HIT_TEXT_LENGTH = 200


@dataclass(frozen=True)
class CheckHit:
    """An element a check's outcome rests on: for an ``absent`` check one that makes it fail, for a ``present``
    check one that makes it pass.

    ``element`` is the element itself: a reference into the tree the check was evaluated on, not a copy, so it is
    valid only while that tree is, and changing it changes that tree. Read it; don't change it. It takes no part in
    equality, hashing or ``repr``: two hits with the same path, tag, attributes and match are equal.
    """

    # the element's path in its tree, as lxml's ``getpath`` writes it (``/tool/inputs/param[2]/validator``)
    path: str
    # the element's tag, as lxml gives it (``{uri}name`` for a namespaced one)
    tag: str
    # the element's attributes as (name, value) pairs, in document order (names as lxml gives them); a tuple, so a
    # hit hashes
    attributes: Tuple[Tuple[str, str], ...]
    # up to CHECK_HIT_TEXT_LENGTH characters of the element's own text, from shortly before the match
    text: str
    # what the check's pattern matched in the element's text; None for a check without a pattern
    match: Optional[str] = None
    # where ``match`` lies in the element's whole text, as (start, end); None for a check without a pattern
    span: Optional[Tuple[int, int]] = None
    # for a present check with ``within``: the path of the within element the hit is under; None otherwise
    within: Optional[str] = None
    # the element, in the tree the check was evaluated on (see above); None only for a hit built by hand
    element: Optional[etree._Element] = field(default=None, compare=False, hash=False, repr=False)


@dataclass(frozen=True)
class UnmatchedElement:
    """A within element of a ``present`` check with ``within`` that has no hit under it, so the check fails there.

    ``element`` is the element itself, as for :class:`CheckHit`: a reference into the tree the check was evaluated
    on, not a copy, valid only while that tree is; don't change it. It takes no part in equality, hashing or ``repr``.
    """

    # the element's path in its tree, as lxml's ``getpath`` writes it (``/tool/inputs/param[2]``); a CheckHit's
    # ``within`` names its within element the same way
    path: str
    # the element's tag, as lxml gives it (``{uri}name`` for a namespaced one)
    tag: str
    # the element's attributes as (name, value) pairs, in document order (names as lxml gives them); a tuple, so it
    # hashes
    attributes: Tuple[Tuple[str, str], ...]
    # the element, in the tree the check was evaluated on (see above); None only for one built by hand
    element: Optional[etree._Element] = field(default=None, compare=False, hash=False, repr=False)


@dataclass(frozen=True)
class CheckEvaluation:
    """The outcome of one check on a tool, with the elements it rests on.

    An ``absent`` check fails on its hits, and passes without any. A ``present`` check passes on its hits; with
    ``within``, it fails on the within elements listed in ``unmatched_within``, those with no hit under them.
    """

    passed: bool
    # every element that decides the outcome (see CheckHit), in document order; per within element for within
    hits: Tuple[CheckHit, ...]
    # present checks with within: the within elements without a hit, which make the check fail, in document order
    unmatched_within: Tuple[UnmatchedElement, ...]


def _element_path(element: etree._Element) -> str:
    return element.getroottree().getpath(element)


def _snippet(text: str, match: Optional[Match[str]]) -> str:
    if len(text) <= CHECK_HIT_TEXT_LENGTH:
        return text
    start = 0
    if match is not None:
        start = max(0, min(match.start() - CHECK_HIT_TEXT_LENGTH // 4, len(text) - CHECK_HIT_TEXT_LENGTH))
    return text[start : start + CHECK_HIT_TEXT_LENGTH]


def _attributes(element: etree._Element) -> Tuple[Tuple[str, str], ...]:
    # lxml reads names and values as str on Python 3
    return cast(Tuple[Tuple[str, str], ...], tuple(element.attrib.items()))


def _hit(counted: _Counted, within: Optional[str] = None) -> CheckHit:
    element, match = counted
    return CheckHit(
        path=_element_path(element),
        tag=element.tag,
        attributes=_attributes(element),
        text=_snippet(_text(element), match),
        match=match.group(0) if match is not None else None,
        span=match.span() if match is not None else None,
        within=within,
        element=element,
    )


def evaluate_check(root: etree._Element, check: PatchCheck) -> CheckEvaluation:
    """Evaluate ``check`` on the tool whose root element is ``root`` as Galaxy does, returning what it rests on.

    ``passed`` is :func:`check_passes`'s answer. Unlike it, every selected element (and every within element) is
    read, so a lint can name each one. The hits and unmatched within elements hold references to elements of
    ``root``'s tree, which isn't copied: keep that tree, and leave it unchanged, while using them. Raises what lxml
    raises for a selector it can't evaluate on this tool.
    """
    body = check.body
    if isinstance(body, AbsentCheck):
        hits = tuple(_hit(counted) for counted in _absent_hits(root, body))
        return CheckEvaluation(passed=not hits, hits=hits, unmatched_within=())
    if body.within is None:
        hits = tuple(_hit(counted) for counted in _present_hits(root, body))
        return CheckEvaluation(passed=bool(hits), hits=hits, unmatched_within=())
    within_hits: List[CheckHit] = []
    unmatched: List[UnmatchedElement] = []
    for site in find(root, body.within):
        site_path = _element_path(site)
        site_hits = [_hit(counted, within=site_path) for counted in _present_hits(site, body)]
        if not site_hits:
            unmatched.append(UnmatchedElement(path=site_path, tag=site.tag, attributes=_attributes(site), element=site))
        within_hits.extend(site_hits)
    return CheckEvaluation(passed=not unmatched, hits=tuple(within_hits), unmatched_within=tuple(unmatched))


def _passes_on_tool(root: etree._Element, check: PatchCheck) -> bool:
    """``check_passes``, with a check lxml can't evaluate on this tool failing rather than stopping its load.

    lxml checks some tag names only when it compares them with an element, so a selector that validated can still
    be refused on a tool that has the elements before it. Such a check is logged once per selector and error in
    this process, however many tools or loads it fails on.
    """
    try:
        return check_passes(root, check)
    except (SyntaxError, KeyError, TypeError, ValueError) as e:
        _warn_unevaluable(check, e)
        return False


def _warn_unevaluable(check: PatchCheck, error: Exception) -> None:
    body = check.body
    within = body.within if isinstance(body, PresentCheck) else None
    seen = (body.path, within, f"{type(error).__name__}: {error}")
    with _unevaluable_lock:
        if seen in _unevaluable:
            return
        _unevaluable.add(seen)
    log.warning(
        "tool patches: a check with path %r%s can't be evaluated on a tool, counted as failing: %s",
        body.path,
        f" within {within!r}" if within is not None else "",
        seen[2],
    )


def warn_unreadable_checks(collection: str, path: str, labels: Sequence[str]) -> None:
    """Warn that the file at ``path`` in ``collection`` holds checks this Galaxy can't read, which don't run (named by
    their labels): once per file and labels in this process, however many tools or loads it serves."""
    seen = (collection, path, tuple(labels))
    with _unreadable_lock:
        if seen in _unreadable:
            return
        _unreadable.add(seen)
    log.warning(
        "tool patches: %s %s has checks Galaxy can't read, not run: %s",
        collection,
        path,
        ", ".join(f'"{label}"' for label in labels),
    )


def failed_checks(root: etree._Element, checks: Sequence[PatchCheck]) -> List[str]:
    """The reasons of the checks that fail on ``root``, in file order; empty when every check passes."""
    return [check.body.reason for check in checks if not _passes_on_tool(root, check)]
