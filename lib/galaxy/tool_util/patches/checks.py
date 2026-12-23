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
from typing import (
    List,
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

# (message, arguments) of the warnings about checks already logged in this process
_warned: Set[Tuple[str, Tuple[str, ...]]] = set()
_warned_lock = threading.Lock()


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


def _absent_passes(root: etree._Element, check: AbsentCheck) -> bool:
    pattern = check.compiled
    return not any(pattern is None or pattern.search(_text(element)) for element in find(root, check.path))


def _present_under(base: etree._Element, check: PresentCheck) -> bool:
    pattern = check.compiled
    for element in find(base, check.path):
        if is_negated(element):
            continue
        if pattern is None or pattern.search(_text(element)):
            return True
    return False


def check_passes(root: etree._Element, check: PatchCheck) -> bool:
    """Whether ``check`` passes on the tool whose root element is ``root``."""
    body = check.body
    if isinstance(body, AbsentCheck):
        return _absent_passes(root, body)
    if body.within is None:
        return _present_under(root, body)
    return all(_present_under(site, body) for site in find(root, body.within))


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


def _warn_once(message: str, *args: str) -> None:
    """Log a warning the first time this process gives it, however many tools or loads repeat it."""
    with _warned_lock:
        if (message, args) in _warned:
            return
        _warned.add((message, args))
    log.warning(message, *args)


def _warn_unevaluable(check: PatchCheck, error: Exception) -> None:
    body = check.body
    within = body.within if isinstance(body, PresentCheck) else None
    _warn_once(
        "tool patches: a check with path %r%s can't be evaluated on a tool, counted as failing: %s",
        body.path,
        f" within {within!r}" if within is not None else "",
        f"{type(error).__name__}: {error}",
    )


def warn_unreadable_checks(collection: str, path: str, labels: Sequence[str]) -> None:
    """Warn that the file at ``path`` in ``collection`` holds checks this Galaxy can't read, which don't run (named by
    their labels): once per file and labels in this process, however many tools or loads it serves."""
    _warn_once(
        "tool patches: %s %s has checks Galaxy can't read, not run: %s",
        collection,
        path,
        ", ".join(f'"{label}"' for label in labels),
    )


def failed_checks(root: etree._Element, checks: Sequence[PatchCheck]) -> List[str]:
    """The reasons of the checks that fail on ``root``, in file order; empty when every check passes."""
    return [check.body.reason for check in checks if not _passes_on_tool(root, check)]
