"""Tests for the public tooling API of galaxy.tool_util.patches: what a patch collection's own tools read."""

from typing import (
    List,
    Optional,
)

import pytest

from galaxy.tool_util.patches import selector_problems
from galaxy.tool_util.patches.model import _check_selector
from galaxy.tool_util.patches.xmlutil import (
    invalid_selector_attributes,
    invalid_selector_tags,
    selector_has_brace_outside_quotes,
    selector_has_whitespace_outside_quotes,
    selector_is_valid,
    selector_uses_not_equal,
    selects_root,
    targets_root_identity,
)
from .test_tool_patches import (
    NOT_EQUAL,
    NOT_EQUAL_SELECTOR,
    SELECTORS_BELOW_THE_ROOT,
    SELECTORS_OF_THE_ROOT,
    SELECTORS_PYTHON_MAY_NOT_TOKENIZE,
    SELECTORS_WITH_A_NAMESPACED_NAME,
    SELECTORS_WITH_A_TAG_LXML_REJECTS,
    SELECTORS_WITH_AN_ATTRIBUTE_LXML_REJECTS,
    SELECTORS_WITH_WHITESPACE_OUTSIDE_QUOTES,
    SPACED_NOT_EQUAL_SELECTOR,
    VALID_SELECTORS,
)

# --- selector problems ---


def first_problem_before_the_api(path: str, element_op: bool) -> Optional[str]:
    """The message ``_check_selector`` raised before ``selector_problems`` existed: its rules in order, first one
    wins. Kept here as the reference the problem list's first item is held to."""
    if selector_has_whitespace_outside_quotes(path):
        return f"whitespace outside a quoted value in selector {path!r}"
    if selector_has_brace_outside_quotes(path):
        return f"namespaced name outside a quoted value in selector {path!r}"
    if targets_root_identity(path):
        return f"selector {path!r} targets a root identity attribute"
    if not selector_is_valid(path):
        return f"invalid selector {path!r}"
    if selector_uses_not_equal(path):
        return f"'!=' is not supported by lxml's ElementPath (it matches nothing): {path}"
    invalid_tags = invalid_selector_tags(path)
    if invalid_tags:
        return f"invalid tag name {invalid_tags[0]!r} in selector {path!r}"
    invalid_attributes = invalid_selector_attributes(path)
    if invalid_attributes:
        return f"invalid attribute name {invalid_attributes[0]!r} in selector {path!r}"
    if element_op and selects_root(path):
        return f"selector {path!r} targets the tool root"
    return None


SELECTOR_CASES = sorted(
    {
        *VALID_SELECTORS,
        *SELECTORS_WITH_WHITESPACE_OUTSIDE_QUOTES,
        *SELECTORS_WITH_A_NAMESPACED_NAME,
        *SELECTORS_PYTHON_MAY_NOT_TOKENIZE,
        *SELECTORS_OF_THE_ROOT,
        *SELECTORS_BELOW_THE_ROOT,
        *(selector for selector, _ in SELECTORS_WITH_A_TAG_LXML_REJECTS),
        *(selector for selector, _ in SELECTORS_WITH_AN_ATTRIBUTE_LXML_REJECTS),
        NOT_EQUAL_SELECTOR,
        SPACED_NOT_EQUAL_SELECTOR,
        "inputs/param[tag!='x']",
        "command[",
        "./@id",
        "@version",
        "./@profile x",
        ".[1]",
        "..",
        "inputs/9x/1y[@2a][@3b='v']",
        "inputs/9x/9x",
        "{ x",
        "./@id/9x",
    }
)


@pytest.mark.parametrize("element_op", [False, True], ids=["selector", "element_op"])
@pytest.mark.parametrize("selector", SELECTOR_CASES)
def test_the_first_selector_problem_is_the_one_load_gives(selector: str, element_op: bool) -> None:
    problems = selector_problems(selector, element_op=element_op)
    expected = first_problem_before_the_api(selector, element_op)
    assert (problems[0] if problems else None) == expected
    if expected is None:
        _check_selector(selector, element_op=element_op)
    else:
        with pytest.raises(ValueError) as e:
            _check_selector(selector, element_op=element_op)
        assert str(e.value) == expected


@pytest.mark.parametrize(
    "selector,element_op,expected",
    [
        pytest.param(
            "inputs/9x/1y[@2a][@3b='v']",
            False,
            [
                "invalid tag name '9x' in selector \"inputs/9x/1y[@2a][@3b='v']\"",
                "invalid tag name '1y' in selector \"inputs/9x/1y[@2a][@3b='v']\"",
                "invalid attribute name '2a' in selector \"inputs/9x/1y[@2a][@3b='v']\"",
                "invalid attribute name '3b' in selector \"inputs/9x/1y[@2a][@3b='v']\"",
            ],
            id="every_name",
        ),
        pytest.param("inputs/9x/9x", False, ["invalid tag name '9x' in selector 'inputs/9x/9x'"], id="a_name_once"),
        pytest.param(
            "inputs/param[@type!='data']/9x",
            False,
            [
                NOT_EQUAL + "inputs/param[@type!='data']/9x",
                "invalid tag name '9x' in selector \"inputs/param[@type!='data']/9x\"",
            ],
            id="not_equal_and_a_tag",
        ),
        pytest.param(
            "{ x",
            False,
            [
                "whitespace outside a quoted value in selector '{ x'",
                "namespaced name outside a quoted value in selector '{ x'",
                "invalid selector '{ x'",
            ],
            id="scans_then_invalid",
        ),
        pytest.param(
            "./@id",
            False,
            ["selector './@id' targets a root identity attribute", "invalid selector './@id'"],
            id="identity_then_invalid",
        ),
        # the rules that read tokens don't run on a selector that doesn't tokenize
        pytest.param("command[9x", False, ["invalid selector 'command[9x'"], id="invalid_stops"),
        pytest.param("./.", True, ["selector './.' targets the tool root"], id="root"),
        pytest.param("./.", False, [], id="root_beside_a_non_element_op"),
        pytest.param(
            "9x/..",
            True,
            ["invalid tag name '9x' in selector '9x/..'", "selector '9x/..' targets the tool root"],
            id="tag_and_root",
        ),
        pytest.param("inputs/param[@name='x']", True, [], id="valid"),
        pytest.param("", False, [], id="empty_reads_the_root"),
    ],
)
def test_selector_problems_lists_every_problem(selector: str, element_op: bool, expected: List[str]) -> None:
    assert selector_problems(selector, element_op=element_op) == expected


def test_selector_problems_reads_a_selector_as_not_an_element_op_by_default() -> None:
    assert selector_problems(".") == []
    assert selector_problems(".", element_op=True) == ["selector '.' targets the tool root"]
