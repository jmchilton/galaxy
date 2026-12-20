"""Tests for the public tooling API of galaxy.tool_util.patches: what a patch collection's own tools read."""

import copy
import hashlib
import logging
import os
from dataclasses import (
    FrozenInstanceError,
    replace,
)
from enum import Enum
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    get_args,
    List,
    Optional,
    Set,
    Tuple,
    Type,
    Union,
)

import pytest
import yaml
from lxml import etree
from pydantic import ValidationError

from galaxy.tool_util.parser import get_tool_source
from galaxy.tool_util.parser.xml import XmlToolSource
from galaxy.tool_util.patches import (
    check_passes,
    check_script_guard,
    CheckEvaluation,
    CheckHit,
    checks as patch_checks,
    ChecksOutcome,
    classify_and_apply,
    CodeEntry,
    collection_digest,
    collection_files_digest,
    CollectionError,
    CollectionRef,
    compare_parameter_models,
    database as patch_database,
    engine,
    evaluate_check,
    evaluate_ops,
    evaluate_patch_file,
    expanded_sha256_problem,
    failed_checks,
    FileEvaluation,
    key_for_path,
    key_info_for_path,
    MismatchReason,
    NotAKeyReason,
    NULL_ENTRY_MESSAGE,
    NULL_MESSAGE,
    NULL_REQUIRED_MESSAGE,
    NULL_VALUE,
    op_touches_dependencies,
    OpApplication,
    OpsApplication,
    OpsEvaluation,
    parameter_model_changed,
    ParameterModelComparison,
    parse_patch_yaml,
    patch_key,
    PatchCollection,
    patches_as_dicts,
    PatchFile,
    PatchPolicy,
    PatchProblem,
    PathKeyInfo,
    script_sha256_problem,
    ScriptGuard,
    ScriptGuardOutcome,
    ScriptGuardResult,
    selector_problems,
    selector_reaches_dependencies,
    SkippedPath,
    ToolPatchDatabase,
    UnitEvaluation,
    UnitMismatch,
    UnitResult,
    UnmatchedElement,
    validate_patch_bytes,
    validate_patch_data,
)
from galaxy.tool_util.patches.checks import CHECK_HIT_TEXT_LENGTH
from galaxy.tool_util.patches.engine import (
    classify,
    EarlierUnit,
    evaluate_unit,
)
from galaxy.tool_util.patches.model import (
    _check_selector,
    PatchCheck,
    PatchOp,
)
from galaxy.tool_util.patches.xmlutil import (
    invalid_selector_attributes,
    invalid_selector_tags,
    selector_attributes,
    selector_has_brace_outside_quotes,
    selector_has_whitespace_outside_quotes,
    selector_is_valid,
    selector_tags,
    selector_uses_not_equal,
    selects_root,
    targets_root_identity,
)
from galaxy.tool_util.unittest_utils import functional_test_tool_path
from galaxy.tool_util.unittest_utils.tool_patches import (
    UPSTREAM,
    write_collection,
)
from .test_tool_patches import (
    ABSENT_BODY,
    ABSENT_REASON,
    ADVISORY,
    ADVISORY_ONLY,
    CHECK_TOOL,
    CHECKS,
    CODES,
    compat_doc,
    DIGITS,
    DIGITS_VALID,
    DRIFTED_SEMICOLON,
    FRAGMENTS_WITH_A_DOCTYPE,
    FUTURE_CHECKS,
    FUTURE_KEY_ABSENT_CHECK,
    future_label,
    FUTURE_TYPE_CHECK,
    GALAXY_CHANGE,
    GUARD_FIXTURES,
    ignored_line,
    ignored_warnings,
    INVALID_PATCH_FILES,
    LABEL_ADD,
    LABEL_PATTERN,
    LABEL_VALIDATOR,
    LETTERS,
    load_db,
    LOCAL_PROBE,
    make_check,
    mixed_python2to3_doc,
    MIXED_SECURITY_APPLIED_COMPAT_MISMATCH,
    NE_OP,
    NOT_EQUAL,
    NOT_EQUAL_SELECTOR,
    OTHERWISE_FIXED_TOOL,
    PARTIAL_FIX_ADVISORY,
    PASSING_CHECKS,
    patch_states,
    PIPE,
    PRESENT_BODY,
    PRESENT_REASON,
    PROBE_SCRIPT,
    PROBE_TOOL,
    PY2_TOOL,
    python2to3_doc,
    QUOTE_LABEL,
    remove_op,
    replace_label_param,
    REQUIREMENT_OP,
    REQUIREMENT_TOOL,
    root_selector_docs,
    ROUND_TRIP_OPS,
    run,
    SCRIPT_GUARD,
    security_and_compat_doc,
    security_doc,
    selector_docs,
    SELECTORS_BELOW_THE_ROOT,
    SELECTORS_OF_THE_ROOT,
    SELECTORS_PYTHON_MAY_NOT_TOKENIZE,
    SELECTORS_WITH_A_NAMESPACED_NAME,
    SELECTORS_WITH_A_TAG_LXML_REJECTS,
    SELECTORS_WITH_AN_ATTRIBUTE_LXML_REJECTS,
    SELECTORS_WITH_WHITESPACE_OUTSIDE_QUOTES,
    SEMICOLON,
    SEMICOLON_AND_PIPE_TOOL,
    SEMICOLON_TOOL,
    sha256_text,
    SPACED_NOT_EQUAL_SELECTOR,
    STILL_SELECTS_ONE,
    text_op,
    TWICE_TOOL,
    unvalidated_check,
    VALID_PATCH_FILES,
    VALID_SELECTORS,
    write_tool,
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
    assert selector_problems(selector, element_op=element_op) == tuple(expected)


@pytest.mark.parametrize(
    "selector,tags,attributes",
    [
        pytest.param("inputs/param[@type!='data']/9x", ["inputs", "param", "9x"], ["type"], id="attribute"),
        pytest.param("inputs/param[tag!='x']", ["inputs", "param", "tag"], [], id="tag"),
        pytest.param("inputs/param[@a!='x'][@1b!='y']", ["inputs", "param"], ["a", "1b"], id="two"),
    ],
)
def test_names_beside_not_equal_read_alike_on_every_python(
    selector: str, tags: List[str], attributes: List[str]
) -> None:
    # Python 3.8 and 3.9 tokenize "type!=" as the name "type!" then "="; the names are those 3.10+ reads
    assert selector_tags(selector) == tags
    assert selector_attributes(selector) == attributes
    problems = selector_problems(selector)
    assert problems[0] == NOT_EQUAL + selector
    # a name only 3.8 and 3.9 read, ending in "!", is no problem; an invalid one is
    assert [p for p in problems[1:] if " name " in p] == [
        f"invalid {'tag' if name in tags else 'attribute'} name {name!r} in selector {selector!r}"
        for name in [*tags, *attributes]
        if name[0].isdigit()
    ]


def test_selector_problems_reads_a_selector_as_not_an_element_op_by_default() -> None:
    assert selector_problems(".") == ()
    assert selector_problems(".", element_op=True) == ("selector '.' targets the tool root",)


def test_the_dependency_checks_are_exported() -> None:
    import galaxy.tool_util.patches as patches
    from galaxy.tool_util.patches import (
        model,
        xmlutil,
    )

    assert {"op_touches_dependencies", "selector_reaches_dependencies"} <= set(patches.__all__)
    assert op_touches_dependencies is model.op_touches_dependencies
    assert selector_reaches_dependencies is xmlutil.selector_reaches_dependencies


# Renamed from "requirements" with no aliases: nothing with the old names was released.
@pytest.mark.parametrize("name", ["op_touches_requirements", "selector_reaches_requirements"])
def test_the_old_requirement_checks_are_not_exported(name: str) -> None:
    import galaxy.tool_util.patches as patches

    assert name not in patches.__all__
    assert not hasattr(patches, name)


def test_no_export_is_named_for_requirements() -> None:
    import galaxy.tool_util.patches as patches

    assert [n for n in patches.__all__ if "requirement" in n.lower()] == []


# (op, what op_touches_dependencies says, what selector_reaches_dependencies says of its selector)
@pytest.mark.parametrize(
    "op,touches,reaches",
    [
        pytest.param(text_op("probe", "probe2", path="requirements/requirement"), True, True, id="selector"),
        pytest.param(text_op("probe", "probe2", path="*"), True, True, id="ambiguous_selector"),
        pytest.param(
            {"add_element": {"parent": ".", "new": "<requirements/>", "position": "first", "occurrences": 1}},
            True,
            False,
            id="fragment",
        ),
        pytest.param(
            text_op("probe", "probe2", path="inputs/param[@name='container_type']"), False, False, id="predicate"
        ),
        pytest.param(QUOTE_LABEL, False, False, id="command"),
        # what the docstrings say: a step naming one of the tags counts anywhere, ``*`` only where Galaxy reads
        # dependencies, and resource and credentials elements aren't dependencies
        pytest.param(text_op("probe", "probe2", path="inputs//container"), True, True, id="tag_anywhere"),
        pytest.param(text_op("probe", "probe2", path="requirements/requirement/.."), True, True, id="parent_step"),
        pytest.param(text_op("probe", "probe2", path="requirements/*"), True, True, id="requirements_children"),
        pytest.param(text_op("probe", "probe2", path="inputs/*"), False, False, id="wildcard_below_inputs"),
        pytest.param(text_op("probe", "probe2", path="requirements/resource"), False, False, id="resource"),
        pytest.param(text_op("probe", "probe2", path="requirements/credentials"), False, False, id="credentials"),
    ],
)
def test_op_touches_dependencies_reads_the_selector_and_fragments(
    op: Dict[str, Any], touches: bool, reaches: bool
) -> None:
    body = PatchOp.model_validate(op).body
    assert op_touches_dependencies(body) is touches
    assert selector_reaches_dependencies(body.selector) is reaches


# The dependency changes policy holds back only a unit that would apply, after the reproducibility cap.
@pytest.mark.parametrize(
    "tool_text,reproducibility,state,code",
    [
        pytest.param(REQUIREMENT_TOOL, "ordinary_inputs", "advisory", "dependency_changes_disabled", id="held_back"),
        pytest.param(REQUIREMENT_TOOL, "rejects_inputs", "advisory", "reproducibility_above_cap", id="cap_first"),
        pytest.param(
            REQUIREMENT_TOOL.replace('version="1.0"', 'version="1.1"'),
            "ordinary_inputs",
            "already_applied",
            None,
            id="already_applied",
        ),
    ],
)
def test_the_dependency_policy_after_the_reproducibility_cap(
    tmp_path: Path, tool_text: str, reproducibility: str, state: str, code: Optional[str]
) -> None:
    tool = write_tool(tmp_path / "req.xml", tool_text)
    doc = security_doc(REQUIREMENT_OP, reproducibility="ordinary_inputs", changes_dependencies=True)
    root = write_collection(tmp_path / "c", {LOCAL_PROBE: doc})
    db = load_db(root, reproducibility=reproducibility, dependency_changes=False)
    (read,) = patch_states(db.apply_patches(tool))
    assert (read.state, read.advisory.code if read.advisory else None) == (state, code)


# --- validation of one file, as data ---

PatchContent = Union[str, Dict[str, Any]]
LOG_PREFIX = "tool patches: test-patches: "


def content_bytes(doc: PatchContent) -> bytes:
    return (doc if isinstance(doc, str) else yaml.safe_dump(doc)).encode("utf-8")


def load_logs(tmp_path: Path, rel: str, doc: PatchContent, caplog: pytest.LogCaptureFixture) -> List[str]:
    """What a collection logs at ERROR when it loads ``doc`` at ``patches/<rel>``."""
    collection = PatchCollection(str(write_collection(tmp_path / "c", {rel: content_bytes(doc).decode("utf-8")})))
    caplog.clear()
    with caplog.at_level(logging.ERROR, logger="galaxy.tool_util.patches"):
        collection.load(f"patches/{rel}")
    return [r.getMessage() for r in caplog.records]


def invalid_file_cases() -> List[Any]:
    """The invalid files the engine tests use, by where they are refused."""
    cases = [pytest.param(p.values[0], id=f"file_{p.id}") for p in INVALID_PATCH_FILES]
    selectors = [
        *SELECTORS_WITH_WHITESPACE_OUTSIDE_QUOTES,
        *SELECTORS_WITH_A_NAMESPACED_NAME,
        *SELECTORS_PYTHON_MAY_NOT_TOKENIZE,
        *(selector for selector, _ in SELECTORS_WITH_A_TAG_LXML_REJECTS),
        *(selector for selector, _ in SELECTORS_WITH_AN_ATTRIBUTE_LXML_REJECTS),
        NOT_EQUAL_SELECTOR,
    ]
    for i, selector in enumerate(selectors):
        cases += [pytest.param(doc, id=f"selector{i}_{where}") for where, doc in selector_docs(selector).items()]
    for i, selector in enumerate(SELECTORS_OF_THE_ROOT):
        cases += [pytest.param(doc, id=f"root{i}_{where}") for where, (doc, _) in root_selector_docs(selector).items()]
    cases += [
        pytest.param(
            security_doc({"remove_element": {"path": "help", "old": f.values[0], "occurrences": 1}}),
            id=f"doctype_{f.id}",
        )
        for f in FRAGMENTS_WITH_A_DOCTYPE
    ]
    cases += [
        pytest.param("format_version: [1\n", id="yaml_error"),
        pytest.param("format_version: 1\nkind: security\nkind: compat\n", id="duplicate_key"),
        pytest.param("format_version: 1\nkind: security\n? [a]\n: b\n", id="unhashable_key"),
        pytest.param("format_version: 1\nkind: security\nwhen: 2026-02-30\n", id="yaml_value_error"),
        pytest.param("", id="empty"),
        pytest.param("- a\n", id="not_a_mapping"),
        pytest.param(security_doc(QUOTE_LABEL, advisory={**ADVISORY, "expanded_sha256": "0" * 64}), id="expanded"),
        pytest.param(
            yaml.safe_dump(security_doc(QUOTE_LABEL, script_sha256=SCRIPT_GUARD)).replace(
                "script_sha256:", '"script\\x5fsha256":'
            ),
            id="script_sha256_not_plain",
        ),
    ]
    return cases


@pytest.mark.parametrize("doc", invalid_file_cases())
def test_validation_gives_the_error_load_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, doc: PatchContent
) -> None:
    rel = "_local/patch_probe/1.0.yml"
    validation = validate_patch_bytes(content_bytes(doc), override=False)
    assert validation.patch is None
    assert validation.problems
    assert validation.error is not None
    assert load_logs(tmp_path, rel, doc, caplog) == [
        f"{LOG_PREFIX}patches/{rel} is invalid, skipped: {validation.error}"
    ]
    assert validation.problems[0].message in validation.error


@pytest.mark.parametrize("doc", [pytest.param(p.values[0], id=p.id) for p in VALID_PATCH_FILES])
def test_valid_files_have_no_problems(doc: Dict[str, Any]) -> None:
    validation = validate_patch_bytes(content_bytes(doc), override=False)
    assert validation.patch is not None
    assert (validation.problems, validation.error) == ((), None)
    assert validation.data == doc


def galaxy_fixture_files() -> List[Tuple[Path, str]]:
    return sorted(
        (collection, str(path.relative_to(collection)))
        for collection in GUARD_FIXTURES.iterdir()
        for path in (collection / "patches").rglob("*.yml")
    )


@pytest.mark.parametrize("collection,rel", galaxy_fixture_files(), ids=lambda v: str(v))
def test_galaxy_fixture_files_validate_as_they_load(collection: Path, rel: str) -> None:
    loaded = PatchCollection(str(collection)).load(rel)
    validation = validate_patch_bytes((collection / rel).read_bytes(), override=Path(rel).name.startswith("@"))
    assert loaded is not None and validation.patch == loaded.patch
    assert validation.problems == ()


def problems_of(doc: PatchContent, override: bool = False) -> List[Tuple[str, str]]:
    return [(p.location, p.message) for p in validate_patch_bytes(content_bytes(doc), override=override).problems]


REPLACE_ROOT_WITH_BAD_FRAGMENTS = {
    "replace_element": {
        "path": "./.",
        "old": "<help>",
        "new": "<!DOCTYPE help><help/>",
        "occurrences": 1,
    }
}


def test_every_problem_of_one_op_is_reported() -> None:
    problems = problems_of(security_doc(REPLACE_ROOT_WITH_BAD_FRAGMENTS))
    # each at the field it is about
    assert [location for location, _ in problems] == [
        "ops[0].replace_element.path",
        "ops[0].replace_element.old",
        "ops[0].replace_element.new",
    ]
    assert problems[0][1] == "selector './.' targets the tool root"
    assert problems[1][1].startswith("old is not an XML fragment: ")
    assert problems[2][1] == "new may not hold a DOCTYPE or entity declarations"


def test_the_first_problem_is_the_validation_error() -> None:
    doc = security_doc(REPLACE_ROOT_WITH_BAD_FRAGMENTS)
    with pytest.raises(ValidationError) as e:
        PatchFile.model_validate(doc)
    # one error, reading as the first rule broken; the others are only in the API
    assert e.value.error_count() == 1
    assert "selector './.' targets the tool root" in str(e.value)
    assert "DOCTYPE" not in str(e.value)
    assert validate_patch_data(doc).error == str(e.value)


def test_problems_across_ops_keep_their_location() -> None:
    doc = security_doc(
        text_op("a", "a", path="inputs/9x/1y"),
        QUOTE_LABEL,
        {"remove_element": {"path": "command[", "old": "<command/>", "occurrences": 1}},
        {"add_element": {"parent": "inputs", "new": "<tool/>", "position": "after:param[@1x]", "occurrences": 1}},
    )
    assert problems_of(doc) == [
        ("ops[0].replace_text.path", "invalid tag name '9x' in selector 'inputs/9x/1y'"),
        ("ops[0].replace_text.path", "invalid tag name '1y' in selector 'inputs/9x/1y'"),
        # a rule on two fields is the op body's
        ("ops[0].replace_text", "old and new are equal"),
        ("ops[2].remove_element.path", "invalid selector 'command['"),
        ("ops[3].add_element.new", "new may not be a <tool> element"),
        ("ops[3].add_element.position", "invalid attribute name '1x' in selector 'param[@1x]'"),
    ]


def test_every_problem_of_a_check_is_reported() -> None:
    doc = security_doc(
        QUOTE_LABEL,
        checks=[
            {"absent": {"path": "", "pattern": "(", "reason": "r"}},
            {"present": {**PRESENT_BODY, "within": "inputs/9x", "path": "{x", "pattern": "["}},
            {"absent": {**ABSENT_BODY, "path": ".", "pattern": "("}},
        ],
    )
    problems = problems_of(doc)
    locations = [
        "checks[0].absent.path",
        "checks[0].absent.pattern",
        "checks[1].present.within",
        "checks[1].present.path",
        "checks[1].present.path",
        "checks[1].present.pattern",
        "checks[2].absent.path",
        "checks[2].absent.pattern",
    ]
    assert [location for location, _ in problems] == locations
    messages = [message for _, message in problems]
    assert messages[0] == "path must be non-empty (an ops selector such as command)"
    assert messages[1].startswith("pattern '(' doesn't compile: ")
    assert messages[2:5] == [
        "invalid tag name '9x' in selector 'inputs/9x'",
        "namespaced name outside a quoted value in selector '{x'",
        "invalid selector '{x'",
    ]
    assert messages[5].startswith("pattern '[' doesn't compile: ")
    assert messages[6] == "a pattern needs a path below the tool root, not '.'"
    assert messages[7].startswith("pattern '(' doesn't compile: ")


def with_check(**body: Any) -> Dict[str, Any]:
    """A file with one check: present with ``within``, else absent; a field given None is left out."""
    kind = "present" if "within" in body else "absent"
    fields = {**(PRESENT_BODY if kind == "present" else ABSENT_BODY), **body}
    return security_doc(QUOTE_LABEL, checks=[{kind: {k: v for k, v in fields.items() if v is not None}}])


# A problem is reported at the field it is about, however deep, and one of the file's own rules at the op or field it
# is about; a rule tying a model's fields together, or about a model as a whole, at that model's location.
NESTED_PROBLEMS = {
    "replace_text_path": (security_doc(text_op("a", "b", path="inputs/9x")), "ops[0].replace_text.path", "invalid"),
    "replace_text_equal": (security_doc(text_op("a", "a")), "ops[0].replace_text", "old and new are equal"),
    "replace_element_path": (security_doc(REPLACE_ROOT_WITH_BAD_FRAGMENTS), "ops[0].replace_element.path", "sel"),
    "replace_element_old": (
        security_doc({"replace_element": {"path": "help", "old": "<help", "new": "<help/>", "occurrences": 1}}),
        "ops[0].replace_element.old",
        "old is not",
    ),
    "replace_element_new": (
        security_doc({"replace_element": {"path": "help", "old": "<help/>", "new": "<tool/>", "occurrences": 1}}),
        "ops[0].replace_element.new",
        "new may not",
    ),
    "replace_element_equal": (
        security_doc({"replace_element": {"path": "help", "old": "<help/>", "new": "<help />", "occurrences": 1}}),
        "ops[0].replace_element",
        "old and new are equal",
    ),
    "add_element_parent": (
        security_doc({"add_element": {"parent": "inputs[", "new": "<param/>", "occurrences": 1}}),
        "ops[0].add_element.parent",
        "invalid selector",
    ),
    "add_element_new": (
        security_doc({"add_element": {"parent": "inputs", "new": "<param", "occurrences": 1}}),
        "ops[0].add_element.new",
        "new is not",
    ),
    "add_element_position": (
        security_doc({"add_element": {"parent": "inputs", "new": "<param/>", "position": "middle", "occurrences": 1}}),
        "ops[0].add_element.position",
        "position must be",
    ),
    "add_element_position_root": (
        security_doc({"add_element": {"parent": "inputs", "new": "<param/>", "position": "after:.", "occurrences": 1}}),
        "ops[0].add_element.position",
        "position must be",
    ),
    "remove_element_path": (
        security_doc({"remove_element": {"path": ".", "old": "<tool/>", "occurrences": 1}}),
        "ops[0].remove_element.path",
        "selector '.' targets the tool root",
    ),
    "remove_element_old": (
        security_doc({"remove_element": {"path": "help", "old": "<help", "occurrences": 1}}),
        "ops[0].remove_element.old",
        "old is not",
    ),
    "op_without_a_body": (security_doc({"kind": "security"}), "ops[0]", "an op needs exactly one"),
    "op_field": (security_doc({**QUOTE_LABEL, "needed_from": "26"}), "ops[0].needed_from", "String should match"),
    "op_body_field": (security_doc(text_op("a", "b", occurrences=0)), "ops[0].replace_text.occurrences", "Input"),
    "absent_path": (with_check(path="inputs[", pattern=None), "checks[0].absent.path", "invalid selector"),
    "absent_pattern_path": (with_check(path="."), "checks[0].absent.path", "a pattern needs a path below"),
    "absent_pattern": (with_check(pattern="("), "checks[0].absent.pattern", "pattern '(' doesn't compile"),
    "present_within": (with_check(within="inputs["), "checks[0].present.within", "invalid selector"),
    "present_path": (with_check(within="inputs", path="param["), "checks[0].present.path", "invalid selector"),
    "present_pattern_path": (with_check(within=".", path="."), "checks[0].present.path", "a pattern needs a path"),
    "present_pattern": (with_check(within="inputs", pattern="["), "checks[0].present.pattern", "pattern '['"),
    "check_without_a_body": (security_doc(QUOTE_LABEL, checks=[{}]), "checks[0]", "a check needs exactly one"),
    "check_field": (with_check(reason=""), "checks[0].absent.reason", "String should have at least 1 character"),
    "script_sha256_path": (
        security_doc(QUOTE_LABEL, script_sha256={**SCRIPT_GUARD, "path": "/abs"}),
        "script_sha256.path",
        "script_sha256 path must be",
    ),
    "advisory_field": (
        security_doc(QUOTE_LABEL, advisory={**ADVISORY, "expanded_sha256": "x"}),
        "advisory.expanded_sha256",
        "String should match",
    ),
    "upstream_entry_field_null": (
        security_doc(QUOTE_LABEL, upstream=[{**UPSTREAM, "subset": None}]),
        "upstream[0].subset",
        NULL_MESSAGE,
    ),
    "galaxy_change_entry_field_null": (
        compat_doc(QUOTE_LABEL, galaxy_change=[{"repo": "galaxyproject/galaxy", "pr": None}]),
        "galaxy_change[0].pr",
        NULL_MESSAGE,
    ),
    "present_within_null": (
        security_doc(QUOTE_LABEL, checks=[{"present": {**PRESENT_BODY, "within": None}}]),
        "checks[0].present.within",
        NULL_MESSAGE,
    ),
    "op_body_null": (
        security_doc({"add_element": {"parent": "inputs", "new": "<param/>", "position": None, "occurrences": 1}}),
        "ops[0].add_element.position",
        NULL_MESSAGE,
    ),
    "file_rule_needed_from": (
        security_doc(QUOTE_LABEL, needed_from="26.1"),
        "needed_from",
        "needed_from is only for files with compat ops",
    ),
    "file_rule_op_needed_from": (
        security_doc({**QUOTE_LABEL, "needed_from": "26.1"}),
        "ops[0].needed_from",
        "op 0: only compat ops have needed_from",
    ),
    "file_rule_compat_op_without_needed_from": (
        compat_doc(QUOTE_LABEL, QUOTE_LABEL, needed_from=None),
        "ops[0]",
        "op 0: compat ops need needed_from",
    ),
    "file_rule_python2to3_op": (
        python2to3_doc(text_op("a", "b", path="help")),
        "ops[0]",
        "op 0: python2to3 ops are replace_text",
    ),
    "file_rule_checks": (compat_doc(QUOTE_LABEL, checks=CHECKS), "checks", "checks are only for"),
    "file_rule_reproducibility": (
        security_doc(QUOTE_LABEL, reproducibility=None),
        "reproducibility",
        "reproducibility is required with ops",
    ),
    "file_rule_reproducibility_identical": (
        compat_doc(QUOTE_LABEL, reproducibility="unusual_inputs"),
        "reproducibility",
        "compat ops must be reproducibility: identical",
    ),
    "file_rule_reproducibility_doc": (
        security_doc(QUOTE_LABEL, reproducibility_doc=" "),
        "reproducibility_doc",
        "reproducibility_doc is required with ops",
    ),
    "file_rule_changes_dependencies": (
        security_doc(QUOTE_LABEL, changes_dependencies=True),
        "changes_dependencies",
        "changes_dependencies must be False for these ops",
    ),
    "file_rule_advisory_kind": (
        {**security_and_compat_doc([QUOTE_LABEL], [text_op("a", "b")]), "advisory": ADVISORY},
        "advisory.kind",
        "the advisory in a mixed file needs kind",
    ),
    # the rules on several of the file's fields stay at the file
    "file_rule_ops_or_advisory": (
        security_doc(ops=None, reproducibility=None, reproducibility_doc=None),
        "",
        "a patch file needs ops, an advisory or both",
    ),
    "file_rule_every_op_kind": (
        security_doc(QUOTE_LABEL, kind="mixed", upstream=[{**UPSTREAM, "kind": "security"}]),
        "",
        "every op in a mixed file needs kind",
    ),
    "file_rule_two_kinds": (
        security_doc({**QUOTE_LABEL, "kind": "security"}, kind="mixed", upstream=[{**UPSTREAM, "kind": "security"}]),
        "",
        "a mixed file needs ops of at least two kinds",
    ),
    "file_rule_op_kind": (
        security_doc({**QUOTE_LABEL, "kind": "python2to3"}),
        "",
        "op kind must equal the file kind 'security'",
    ),
    "file_rule_advisory_only": (
        security_doc(ops=None, advisory=ADVISORY),
        "",
        "an advisory-only file can't carry ['reproducibility', 'reproducibility_doc']",
    ),
    "file_rule_compat_dependencies": (
        {**security_and_compat_doc([QUOTE_LABEL], [REQUIREMENT_OP]), "reproducibility": "unusual_inputs"},
        "",
        "compat ops in a mixed file can't touch dependencies",
    ),
}


@pytest.mark.parametrize("doc,location,message", NESTED_PROBLEMS.values(), ids=NESTED_PROBLEMS.keys())
def test_a_problem_is_reported_at_the_field_it_is_about(doc: Dict[str, Any], location: str, message: str) -> None:
    validation = validate_patch_data(doc)
    assert validation.patch is None and validation.error is not None
    assert validation.problems[0].location == location
    assert validation.problems[0].message.startswith(message)
    # load's error reads as before: the location of the model whose validator found it, the first message
    assert validation.problems[0].message in validation.error


STRICT_AND_NULL_PROBLEMS = {
    "format_version_true": (security_doc(QUOTE_LABEL, format_version=True), "format_version", "Input should be 1"),
    "format_version_float": (security_doc(QUOTE_LABEL, format_version=1.0), "format_version", "Input should be 1"),
    "vulnerable_one": (
        security_doc(QUOTE_LABEL, advisory={**ADVISORY, "vulnerable": 1}),
        "advisory.vulnerable",
        "Input should be True or 'unknown'",
    ),
    "vulnerable_float": (
        security_doc(QUOTE_LABEL, advisory={**ADVISORY, "vulnerable": 1.0}),
        "advisory.vulnerable",
        "Input should be True or 'unknown'",
    ),
    "needed_from_null": ({**compat_doc(QUOTE_LABEL), "needed_from": None}, "needed_from", NULL_MESSAGE),
    "upstream_null": ({**security_doc(QUOTE_LABEL), "upstream": None}, "upstream", NULL_MESSAGE),
    "provenance_null": ({**security_doc(QUOTE_LABEL), "provenance": None}, "provenance", NULL_MESSAGE),
    "advisory_kind_null": (
        security_doc(QUOTE_LABEL, advisory={**ADVISORY, "kind": None}),
        "advisory.kind",
        NULL_MESSAGE,
    ),
    "op_kind_null": (security_doc({**QUOTE_LABEL, "kind": None}), "ops[0].kind", NULL_MESSAGE),
    "upstream_entry_null": (security_doc(QUOTE_LABEL, upstream=[UPSTREAM, None]), "upstream[1]", NULL_ENTRY_MESSAGE),
    "galaxy_change_entry_null": (compat_doc(QUOTE_LABEL, galaxy_change=[None]), "galaxy_change[0]", NULL_ENTRY_MESSAGE),
    "op_entry_null": (security_doc(QUOTE_LABEL, ops=[QUOTE_LABEL, None]), "ops[1]", NULL_ENTRY_MESSAGE),
    "check_entry_null": (security_doc(QUOTE_LABEL, checks=[None]), "checks[0]", NULL_ENTRY_MESSAGE),
    "format_version_null": (
        {**security_doc(QUOTE_LABEL), "format_version": None},
        "format_version",
        NULL_REQUIRED_MESSAGE,
    ),
    "kind_null": ({**security_doc(QUOTE_LABEL), "kind": None}, "kind", NULL_REQUIRED_MESSAGE),
    "upstream_entry_required_null": (
        security_doc(QUOTE_LABEL, upstream=[UPSTREAM, {**UPSTREAM, "repo": None}]),
        "upstream[1].repo",
        NULL_REQUIRED_MESSAGE,
    ),
    "galaxy_change_entry_required_null": (
        compat_doc(QUOTE_LABEL, galaxy_change=[{"repo": None, "pr": 2}]),
        "galaxy_change[0].repo",
        NULL_REQUIRED_MESSAGE,
    ),
    "op_body_required_null": (
        security_doc({"replace_text": {**text_op("a", "b")["replace_text"], "path": None}}),
        "ops[0].replace_text.path",
        NULL_REQUIRED_MESSAGE,
    ),
    "check_required_null": (
        security_doc(QUOTE_LABEL, checks=[{"present": {**PRESENT_BODY, "path": None}}]),
        "checks[0].present.path",
        NULL_REQUIRED_MESSAGE,
    ),
    "advisory_required_null": (
        security_doc(QUOTE_LABEL, advisory={**ADVISORY, "code": None}),
        "advisory.code",
        NULL_REQUIRED_MESSAGE,
    ),
}


@pytest.mark.parametrize("doc,location,message", STRICT_AND_NULL_PROBLEMS.values(), ids=STRICT_AND_NULL_PROBLEMS.keys())
def test_strict_types_and_nulls_are_problems_with_loads_messages(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, doc: Dict[str, Any], location: str, message: str
) -> None:
    validation = validate_patch_bytes(content_bytes(doc), override=False)
    assert validation.patch is None
    assert validation.problems == (PatchProblem(location, message),)
    rel = "_local/patch_probe/1.0.yml"
    (logged,) = load_logs(tmp_path, rel, doc, caplog)
    assert logged == f"{LOG_PREFIX}patches/{rel} is invalid, skipped: {validation.error}"
    assert f"\n  {message} [type=" in logged


def test_every_null_entry_and_key_is_a_problem_at_its_own_location() -> None:
    doc = security_doc(
        upstream=[None, {**UPSTREAM, "repo": None, "subset": None}],
        ops=[QUOTE_LABEL, None],
        checks=[None],
        advisory={**ADVISORY, "code": None, "kind": None},
    )
    validation = validate_patch_data({**doc, "format_version": None})
    assert validation.patch is None and validation.error is not None
    assert validation.problems == (
        PatchProblem("format_version", NULL_REQUIRED_MESSAGE),
        PatchProblem("upstream[0]", NULL_ENTRY_MESSAGE),
        PatchProblem("upstream[1].repo", NULL_REQUIRED_MESSAGE),
        PatchProblem("upstream[1].subset", NULL_MESSAGE),
        PatchProblem("ops[1]", NULL_ENTRY_MESSAGE),
        PatchProblem("checks[0]", NULL_ENTRY_MESSAGE),
        PatchProblem("advisory.code", NULL_REQUIRED_MESSAGE),
        PatchProblem("advisory.kind", NULL_MESSAGE),
    )
    assert validation.error.count(f"[type={NULL_VALUE},") == 8


def test_every_null_of_galaxy_change_is_a_problem_at_its_own_location() -> None:
    doc = compat_doc(QUOTE_LABEL, galaxy_change=[{"repo": None}, None, {"repo": "galaxyproject/galaxy", "pr": None}])
    validation = validate_patch_data(doc)
    assert validation.patch is None
    assert validation.problems == (
        PatchProblem("galaxy_change[0].repo", NULL_REQUIRED_MESSAGE),
        PatchProblem("galaxy_change[1]", NULL_ENTRY_MESSAGE),
        PatchProblem("galaxy_change[2].pr", NULL_MESSAGE),
    )


# metadata entries holding a null on a required key, and the same entries with a wrongly typed value instead
REQUIRED_NULL_ENTRIES = {
    "upstream": (
        lambda entries: security_doc(QUOTE_LABEL, upstream=entries),
        {**UPSTREAM, "repo": None},
        {**UPSTREAM, "repo": 5},
        UPSTREAM,
        "upstream[0].repo",
    ),
    "galaxy_change": (
        lambda entries: compat_doc(QUOTE_LABEL, galaxy_change=entries),
        {"repo": None, "pr": 2},
        {"repo": 5, "pr": 2},
        GALAXY_CHANGE[0],
        "galaxy_change[0].repo",
    ),
}


@pytest.mark.parametrize(
    "make,null_entry,wrong_entry,entry,location",
    REQUIRED_NULL_ENTRIES.values(),
    ids=REQUIRED_NULL_ENTRIES.keys(),
)
def test_a_required_null_in_metadata_is_a_problem_where_a_wrongly_typed_value_is_dropped(
    make: Callable[[List[Any]], Dict[str, Any]], null_entry: Any, wrong_entry: Any, entry: Any, location: str
) -> None:
    wrong = validate_patch_data(make([wrong_entry, entry]))
    assert wrong.patch is not None and wrong.problems == ()
    assert wrong.dropped == (f"{location.split('.')[0]} dropped (repo: Input should be a valid string)",)
    null = validate_patch_bytes(content_bytes(make([null_entry, entry])), override=False)
    assert null.patch is None and null.dropped == ()
    assert null.problems == (PatchProblem(location, NULL_REQUIRED_MESSAGE),)
    # a wrongly typed value beside it is reported with it, not dropped
    both = validate_patch_data(make([null_entry, wrong_entry]))
    assert both.patch is None
    assert both.problems == (
        PatchProblem(location, NULL_REQUIRED_MESSAGE),
        PatchProblem(location.replace("[0]", "[1]"), "Input should be a valid string"),
    )


@pytest.mark.parametrize("field", ["level", "message", "actions"])
def test_a_required_null_in_a_code_leaves_the_collection_without_its_codes(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, field: str
) -> None:
    with pytest.raises(ValidationError) as e:
        CodeEntry.model_validate({**CODES["partial_fix"], field: None})
    assert [(err["loc"], err["type"], err["msg"]) for err in e.value.errors()] == [
        ((field,), NULL_VALUE, NULL_REQUIRED_MESSAGE)
    ]
    codes = {"partial_fix": {**CODES["partial_fix"], field: None}, "other": CODES["partial_fix"]}
    with caplog.at_level(logging.ERROR, logger="galaxy.tool_util.patches"):
        collection = PatchCollection(str(write_collection(tmp_path / "c", {}, codes=codes)))
    (logged,) = [r.getMessage() for r in caplog.records]
    assert logged.startswith(f"{LOG_PREFIX}codes.yml is unusable, read without it: ")
    assert f"\ncodes.partial_fix.{field}\n  {NULL_REQUIRED_MESSAGE} [type={NULL_VALUE}," in logged
    # not just that code left out: the collection reads without codes.yml
    assert (collection.code("partial_fix"), collection.code("other")) == (None, None)
    doc = security_doc(**ADVISORY_ONLY, advisory={**PARTIAL_FIX_ADVISORY, "code": "other"})
    (state,) = probe_evaluation(tmp_path, doc, code=collection.code).states
    assert state.advisory is not None
    assert (state.advisory.level, state.advisory.message) == (None, None)


def test_a_wrongly_typed_value_in_a_code_leaves_only_that_code_out(tmp_path: Path) -> None:
    codes = {"partial_fix": {**CODES["partial_fix"], "level": 5}, "other": CODES["partial_fix"]}
    collection = PatchCollection(str(write_collection(tmp_path / "c", {}, codes=codes)))
    assert collection.code("partial_fix") is None
    assert collection.code("other") == CodeEntry.model_validate(CODES["partial_fix"])


def test_the_null_messages_are_exported() -> None:
    import galaxy.tool_util.patches as patches

    assert {"NULL_VALUE", "NULL_MESSAGE", "NULL_ENTRY_MESSAGE", "NULL_REQUIRED_MESSAGE"} <= set(patches.__all__)
    assert (NULL_VALUE, NULL_MESSAGE, NULL_ENTRY_MESSAGE, NULL_REQUIRED_MESSAGE) == (
        "null_value",
        "Input is null; leave the key out",
        "Input is null; leave the entry out",
        "Input is null; give the key a value",
    )


def test_a_pattern_on_an_unreadable_path_reports_the_path_only() -> None:
    # where a pattern reads is a question for a path that reads
    assert problems_of(security_doc(QUOTE_LABEL, checks=[{"absent": {**ABSENT_BODY, "path": ""}}])) == [
        ("checks[0].absent.path", "path must be non-empty (an ops selector such as command)")
    ]


def test_every_file_rule_broken_is_reported() -> None:
    doc = security_doc(
        QUOTE_LABEL,
        {**QUOTE_LABEL, "needed_from": "26.1"},
        reproducibility=None,
        reproducibility_doc=" ",
        needed_from="26.1",
        changes_dependencies=True,
    )
    assert problems_of(doc) == [
        ("ops[1].needed_from", "op 1: only compat ops have needed_from"),
        ("needed_from", "needed_from is only for files with compat ops"),
        ("reproducibility", "reproducibility is required with ops"),
        ("reproducibility_doc", "reproducibility_doc is required with ops"),
        ("changes_dependencies", "changes_dependencies must be False for these ops"),
    ]


def test_ops_without_a_kind_in_a_mixed_file_stop_the_rules_reading_kinds() -> None:
    doc = security_doc(QUOTE_LABEL, kind="mixed", advisory=ADVISORY, reproducibility=None)
    assert problems_of(doc) == [
        ("", "every op in a mixed file needs kind"),
        ("advisory.kind", "the advisory in a mixed file needs kind"),
        ("reproducibility", "reproducibility is required with ops"),
    ]


def test_file_rules_wait_for_the_fields() -> None:
    # pydantic reports every field's errors together; the file's rules run once the fields validate, as at load
    doc = security_doc(
        {"replace_text": {"path": 1, "old": "a", "new": "b", "occurrences": 1}}, text_op("a", "a"), needed_from="26.1"
    )
    assert problems_of(doc) == [
        ("ops[0].replace_text.path", "Input should be a valid string"),
        ("ops[1].replace_text", "old and new are equal"),
    ]


def test_yaml_errors_are_problems_of_the_whole_file() -> None:
    validation = validate_patch_bytes(b"format_version: [1\n", override=False)
    assert validation.data is None
    assert [p.location for p in validation.problems] == [""]
    assert validation.error == validation.problems[0].message


@pytest.mark.parametrize("override", [False, True])
def test_collection_rules_are_reported_together(override: bool) -> None:
    content = yaml.safe_dump(
        security_doc(QUOTE_LABEL, script_sha256=SCRIPT_GUARD, advisory={**ADVISORY, "expanded_sha256": "0" * 64})
    ).replace("script_sha256:", '"script\\x5fsha256":')
    plain_key = ("script_sha256", "script_sha256 must be written as a plain key")
    expected = (
        [plain_key]
        if override
        else [
            ("advisory.expanded_sha256", "expanded_sha256 is only for per-changeset overrides"),
            plain_key,
        ]
    )
    validation = validate_patch_bytes(content.encode(), override=override)
    assert [(p.location, p.message) for p in validation.problems] == expected
    assert validation.error == expected[0][1]
    # what is read from a file that fails to load
    assert validation.data == parse_patch_yaml(content.encode())


def test_collection_rules_on_their_own() -> None:
    patch = PatchFile.model_validate(security_doc(QUOTE_LABEL, advisory={**ADVISORY, "expanded_sha256": "0" * 64}))
    assert expanded_sha256_problem(patch, override=False) == "expanded_sha256 is only for per-changeset overrides"
    assert expanded_sha256_problem(patch, override=True) is None
    guarded = PatchFile.model_validate(security_doc(QUOTE_LABEL, script_sha256=SCRIPT_GUARD))
    assert script_sha256_problem(guarded, b"script_sha256: ...") is None
    assert script_sha256_problem(guarded, b"") == "script_sha256 must be written as a plain key"
    assert script_sha256_problem(patch, b"") is None


def test_validate_patch_data_needs_no_collection_and_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    doc = security_doc(QUOTE_LABEL, note="x", upstream=[{"repo": "x"}])
    with caplog.at_level(logging.DEBUG):
        validation = validate_patch_data(doc)
        invalid = validate_patch_data(security_doc(text_op("a", "a")))
    assert caplog.records == []
    assert validation.patch is not None
    assert validation.ignored == ("note",)
    assert len(validation.dropped) == 1 and validation.dropped[0].startswith("upstream[0] dropped")
    assert (invalid.ignored, invalid.dropped) == ((), ())
    assert invalid.problems == (PatchProblem("ops[0].replace_text", "old and new are equal"),)


def test_validation_sets_aside_a_check_galaxy_cant_read() -> None:
    doc = security_doc(QUOTE_LABEL, checks=[*CHECKS, FUTURE_KEY_ABSENT_CHECK])
    for validation in (validate_patch_data(doc), validate_patch_bytes(content_bytes(doc), override=False)):
        assert validation.patch is not None and validation.problems == ()
        assert validation.patch.unreadable_checks == [future_label(FUTURE_KEY_ABSENT_CHECK)]
        assert validation.unreadable_checks == (future_label(FUTURE_KEY_ABSENT_CHECK),)
        assert [check.body.reason for check in validation.patch.checks or []] == [ABSENT_REASON, PRESENT_REASON]


def test_validation_of_a_file_invalid_beside_a_check_galaxy_cant_read_gives_the_problems_as_written() -> None:
    # the file is refused whatever its checks: the problems are those load logs, the entry's included
    doc = security_doc({**QUOTE_LABEL, "note": "x"}, checks=[*CHECKS, FUTURE_TYPE_CHECK])
    validation = validate_patch_data(doc)
    assert validation.patch is None and validation.unreadable_checks == ()
    assert validation.problems == (
        PatchProblem("ops[0].note", "Extra inputs are not permitted"),
        PatchProblem("checks[2].forbidden", "Extra inputs are not permitted"),
    )


# --- an op body's op type ---

OP_OF_EACH_TYPE = {
    "replace_text": QUOTE_LABEL,
    "replace_element": DIGITS_VALID,
    "add_element": {"add_element": {"parent": "inputs", "new": '<param name="d" type="text"/>', "occurrences": 1}},
    "remove_element": {"remove_element": {"path": "help", "old": "<help>Old help.</help>", "occurrences": 1}},
}


@pytest.mark.parametrize("op_type,op", OP_OF_EACH_TYPE.items(), ids=OP_OF_EACH_TYPE.keys())
def test_an_op_body_names_its_op_type(op_type: str, op: Dict[str, Any]) -> None:
    body = PatchOp.model_validate({**op, "kind": "security"}).body
    assert body.op_type == op_type
    assert list(op) == [op_type]
    # also in a validated file, and for a body validated on its own
    assert PatchFile.model_validate(security_doc(op)).ops is not None
    assert type(body).model_validate(op[op_type]).op_type == op_type
    # read only, and not a field: dumps don't change
    with pytest.raises(AttributeError):
        body.op_type = "replace_text"  # type: ignore[misc]
    assert "op_type" not in type(body).model_fields and "op_type" not in body.model_dump()


def test_every_op_type_is_a_patch_op_key() -> None:
    bodies = {name for name in PatchOp.model_fields if name not in ("kind", "needed_from")}
    assert set(OP_OF_EACH_TYPE) == bodies
    for name in bodies:
        (body_type,) = [arg for arg in get_args(PatchOp.model_fields[name].annotation) if arg is not type(None)]
        assert body_type.model_validate(OP_OF_EACH_TYPE[name][name]).op_type == name


# --- the collection walk: what it skips, and the key of a path ---

WALK_DOC = security_doc(QUOTE_LABEL)
CHANGESET = "0123456789ab"
FULL_CHANGESET = "0123456789abcdef0123456789abcdef01234567"
INDEXED = {
    "_local/patch_probe/1.0.yml": ("_local", "patch_probe", "1.0"),
    "_local/Patch Probe/1.0+galaxy0.yml": ("_local", "Patch Probe", "1.0+galaxy0"),
    "owner1/repo_a/patch_probe/1.0.yml": ("owner1", "repo_a", "patch_probe", "1.0"),
    f"owner1/repo_a/patch_probe/1.0/@{CHANGESET}.yml": ("owner1", "repo_a", "patch_probe", "1.0"),
    f"owner1/repo_a/patch_probe/2.0/@{FULL_CHANGESET}.yml": ("owner1", "repo_a", "patch_probe", "2.0"),
    "_lost_and_foundx/repo_a/patch_probe/1.0.yml": ("_lost_and_foundx", "repo_a", "patch_probe", "1.0"),
}
REFUSED = {
    "stray.yml": "patch file at the wrong depth",
    "owner1/stray.yml": "patch file at the wrong depth",
    "owner1/repo_a/stray.yml": "patch file at the wrong depth",
    "_local/stray.yml": "patch file at the wrong depth",
    ".hidden/repo_a/patch_probe/1.0.yml": "'.hidden' is not a key segment",
    "owner1/.repo/patch_probe/1.0.yml": "'.repo' is not a key segment",
    "owner1/repo_a/.tool/1.0.yml": "'.tool' is not a key segment",
    "owner1/repo_a/patch_probe/.1.0.yml": "'.1.0' is not a key segment",
    "owner1/repo_a/patch_probe/.v/@0123456789ab.yml": "'.v' is not a key segment",
    "_local/CONVERTER_x/1.0.yml": "tool ids starting with CONVERTER_ or __ are reserved for Galaxy's internal tools",
    "_local/__x/1.0.yml": "tool ids starting with CONVERTER_ or __ are reserved for Galaxy's internal tools",
    "_local/patch_probe/1.0/@0123456789ab.yml": "per-changeset overrides need a Tool Shed key",
    "owner1/repo_a/patch_probe/3.0/@0123.yml": "override names are @<12 or 40 hex digits>.yml",
    "owner1/repo_a/patch_probe/3.0/0123456789ab.yml": "override names are @<12 or 40 hex digits>.yml",
    "owner1/repo_a/patch_probe/3.0/@0123456789ab/x.yml": "override names are @<12 or 40 hex digits>.yml",
}
SKIPPED = {
    "README.md": "not a patch file",
    "owner1/repo_a/notes.txt": "not a patch file",
    "_lost_and_found/patch_probe/1.0.yml": "Galaxy doesn't read _lost_and_found",
    "owner1/repo_a/patch_probe/1.0.exclusions.yml": "an exclusions file, not a patch file",
    "owner1/repo_a/patch_probe/1.0.yaml": "not a patch file",
    "owner1/repo_a/patch_probe/3.0/notes.txt": "not a patch file",
}


def walk_fixture(tmp_path: Path) -> Path:
    return write_collection(tmp_path / "c", dict.fromkeys([*INDEXED, *REFUSED, *SKIPPED], WALK_DOC))


def test_the_walk_reports_what_it_skips(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR, logger="galaxy.tool_util.patches"):
        collection = PatchCollection(str(walk_fixture(tmp_path)))
    logged = [r.getMessage() for r in caplog.records]
    skipped = collection.skipped
    # a directory the walk refuses or skips is one entry
    directories = {
        ".hidden/repo_a/patch_probe/1.0.yml": "patches/.hidden",
        "owner1/.repo/patch_probe/1.0.yml": "patches/owner1/.repo",
        "owner1/repo_a/.tool/1.0.yml": "patches/owner1/repo_a/.tool",
        "owner1/repo_a/patch_probe/.v/@0123456789ab.yml": "patches/owner1/repo_a/patch_probe/.v",
        "_local/CONVERTER_x/1.0.yml": "patches/_local/CONVERTER_x",
        "_local/__x/1.0.yml": "patches/_local/__x",
        "_local/patch_probe/1.0/@0123456789ab.yml": "patches/_local/patch_probe/1.0",
        "owner1/repo_a/patch_probe/3.0/@0123456789ab/x.yml": "patches/owner1/repo_a/patch_probe/3.0/@0123456789ab",
        "_lost_and_found/patch_probe/1.0.yml": "patches/_lost_and_found",
    }
    expected = {
        SkippedPath(directories.get(rel, f"patches/{rel}"), reason, refused=rel in REFUSED)
        for rel, reason in [*REFUSED.items(), *SKIPPED.items()]
    }
    assert set(skipped) == expected
    assert len(skipped) == len(expected)
    # in walk order: a directory's files, then its subdirectories, each in name order
    assert [s.path for s in skipped[:3]] == ["patches/README.md", "patches/stray.yml", "patches/.hidden"]
    assert PatchCollection(collection.root).skipped == skipped
    # every refusal is logged, as before
    assert logged == [f"tool patches: test-patches: refusing {s.path}: {s.reason}" for s in skipped if s.refused]
    assert isinstance(collection.skipped, tuple)


def test_key_for_path_agrees_with_the_walk(tmp_path: Path) -> None:
    root = walk_fixture(tmp_path)
    collection = PatchCollection(str(root))
    files = sorted(str(p.relative_to(root)) for p in (root / "patches").rglob("*") if p.is_file())
    assert len(files) == len(INDEXED) + len(REFUSED) + len(SKIPPED)
    indexed = set(collection.paths())
    assert indexed == {f"patches/{rel}" for rel in INDEXED}
    for rel in files:
        key = key_for_path(rel)
        if rel not in indexed:
            assert key is None, rel
        elif "/@" in rel:
            changeset = rel.rsplit("@", 1)[1][: -len(".yml")]
            assert key is not None and collection.override_for(key, changeset) == rel
        else:
            assert key is not None and collection.version_file(key) == rel
    assert {key_for_path(f"patches/{rel}") for rel in INDEXED} == set(INDEXED.values()) == collection.keys()


def test_key_for_path_cant_see_what_the_walk_refuses_by_looking_at_files(tmp_path: Path) -> None:
    root = walk_fixture(tmp_path)
    outside = tmp_path / "outside.yml"
    outside.write_text(yaml.safe_dump(WALK_DOC))
    os.symlink(outside, root / "patches" / "_local" / "patch_probe" / "4.0.yml")
    (root / "patches" / "_local" / "patch_probe" / "5.0.yml").mkdir()
    collection = PatchCollection(str(root))
    refused = {s.path: s.reason for s in collection.skipped if s.refused}
    assert refused["patches/_local/patch_probe/4.0.yml"] == "it resolves outside the collection"
    assert refused["patches/_local/patch_probe/5.0.yml"] == "per-changeset overrides need a Tool Shed key"
    assert key_for_path("patches/_local/patch_probe/4.0.yml") == ("_local", "patch_probe", "4.0")
    assert key_for_path("patches/_local/patch_probe/5.0.yml") == ("_local", "patch_probe", "5.0")


@pytest.mark.parametrize(
    "rel",
    [
        "patches",
        "patches/",
        "other/_local/patch_probe/1.0.yml",
        "patches/_local/patch_probe/1.0",
        "patches/_local/patch_probe/.yml",
        "patches/_local/patch_probe/1.0.exclusions.yml",
        "patches/_local//1.0.yml",
        "patches/_local/../1.0.yml",
        "patches/owner1/repo_a/patch_probe/1.0/@0123456789ab.yaml",
        "patches/owner1/repo_a/patch_probe/1.0/@0123456789AB.yml",
        "patches/owner1/repo_a/patch_probe/1.0/x/@0123456789ab.yml",
        "patches/_lost_and_found/repo_a/patch_probe/1.0.yml",
        "./patches/_local/patch_probe/1.0.yml",
    ],
)
def test_key_for_path_of_paths_the_walk_doesnt_index(rel: str) -> None:
    assert key_for_path(rel) is None


# the reason key_info_for_path gives each path of the walk fixture the walk doesn't index, and the name it is about
NOT_A_KEY = {
    "stray.yml": (NotAKeyReason.WRONG_DEPTH, "stray.yml"),
    "owner1/stray.yml": (NotAKeyReason.WRONG_DEPTH, "stray.yml"),
    "owner1/repo_a/stray.yml": (NotAKeyReason.WRONG_DEPTH, "stray.yml"),
    "_local/stray.yml": (NotAKeyReason.WRONG_DEPTH, "stray.yml"),
    ".hidden/repo_a/patch_probe/1.0.yml": (NotAKeyReason.NOT_A_SEGMENT, ".hidden"),
    "owner1/.repo/patch_probe/1.0.yml": (NotAKeyReason.NOT_A_SEGMENT, ".repo"),
    "owner1/repo_a/.tool/1.0.yml": (NotAKeyReason.NOT_A_SEGMENT, ".tool"),
    "owner1/repo_a/patch_probe/.1.0.yml": (NotAKeyReason.NOT_A_SEGMENT, ".1.0"),
    "owner1/repo_a/patch_probe/.v/@0123456789ab.yml": (NotAKeyReason.NOT_A_SEGMENT, ".v"),
    "_local/CONVERTER_x/1.0.yml": (NotAKeyReason.BUNDLED_TOOL, "CONVERTER_x"),
    "_local/__x/1.0.yml": (NotAKeyReason.BUNDLED_TOOL, "__x"),
    "_local/patch_probe/1.0/@0123456789ab.yml": (NotAKeyReason.LOCAL_OVERRIDE, "1.0"),
    "owner1/repo_a/patch_probe/3.0/@0123.yml": (NotAKeyReason.OVERRIDE_NAME, "@0123.yml"),
    "owner1/repo_a/patch_probe/3.0/0123456789ab.yml": (NotAKeyReason.OVERRIDE_NAME, "0123456789ab.yml"),
    "owner1/repo_a/patch_probe/3.0/@0123456789ab/x.yml": (NotAKeyReason.OVERRIDE_NAME, "@0123456789ab"),
    "README.md": (NotAKeyReason.NOT_A_PATCH_FILE, "README.md"),
    "owner1/repo_a/notes.txt": (NotAKeyReason.NOT_A_PATCH_FILE, "notes.txt"),
    "_lost_and_found/patch_probe/1.0.yml": (NotAKeyReason.LOST_AND_FOUND, "_lost_and_found"),
    "owner1/repo_a/patch_probe/1.0.exclusions.yml": (NotAKeyReason.EXCLUSIONS_FILE, "1.0.exclusions.yml"),
    "owner1/repo_a/patch_probe/1.0.yaml": (NotAKeyReason.NOT_A_PATCH_FILE, "1.0.yaml"),
    "owner1/repo_a/patch_probe/3.0/notes.txt": (NotAKeyReason.NOT_A_PATCH_FILE, "notes.txt"),
}
# the walk's reasons, as key_info_for_path gives them
WALK_REASONS = {
    "patch file at the wrong depth": NotAKeyReason.WRONG_DEPTH,
    "tool ids starting with CONVERTER_ or __ are reserved for Galaxy's internal tools": NotAKeyReason.BUNDLED_TOOL,
    "per-changeset overrides need a Tool Shed key": NotAKeyReason.LOCAL_OVERRIDE,
    "override names are @<12 or 40 hex digits>.yml": NotAKeyReason.OVERRIDE_NAME,
    "not a patch file": NotAKeyReason.NOT_A_PATCH_FILE,
    "Galaxy doesn't read _lost_and_found": NotAKeyReason.LOST_AND_FOUND,
    "an exclusions file, not a patch file": NotAKeyReason.EXCLUSIONS_FILE,
}


def test_key_info_for_path_agrees_with_the_walk(tmp_path: Path) -> None:
    root = walk_fixture(tmp_path)
    collection = PatchCollection(str(root))
    assert set(NOT_A_KEY) == {*REFUSED, *SKIPPED}
    for rel, key in INDEXED.items():
        info = key_info_for_path(f"patches/{rel}")
        changeset = rel.rsplit("@", 1)[1][: -len(".yml")] if "/@" in rel else None
        assert info == PathKeyInfo(key=key, changeset=changeset), rel
        assert info.override is (changeset is not None)
        if changeset is not None:
            assert collection.override_for(key, changeset) == f"patches/{rel}"
        else:
            assert collection.version_file(key) == f"patches/{rel}"
    for rel, (reason, name) in NOT_A_KEY.items():
        path = f"patches/{rel}"
        info = key_info_for_path(path)
        assert info == PathKeyInfo(reason=reason, name=name), rel
        assert not info.override and key_for_path(path) is None
        # the walk refused or skipped the same segment, for the same reason
        (skipped,) = [s for s in collection.skipped if path == s.path or path.startswith(f"{s.path}/")]
        segment = skipped.path.rsplit("/", 1)[1]
        if reason is NotAKeyReason.NOT_A_SEGMENT:
            assert skipped.reason == f"{name!r} is not a key segment" and segment in (name, f"{name}.yml")
        else:
            assert (WALK_REASONS[skipped.reason], segment) == (reason, name)
    # every reason but outside_patches is reached by a file in the collection
    assert {reason for reason, _ in NOT_A_KEY.values()} == set(NotAKeyReason) - {NotAKeyReason.OUTSIDE_PATCHES}


@pytest.mark.parametrize(
    "rel,reason,name",
    [
        ("patches", NotAKeyReason.OUTSIDE_PATCHES, None),
        ("other/_local/patch_probe/1.0.yml", NotAKeyReason.OUTSIDE_PATCHES, None),
        ("./patches/_local/patch_probe/1.0.yml", NotAKeyReason.OUTSIDE_PATCHES, None),
        ("patches/", NotAKeyReason.NOT_A_PATCH_FILE, ""),
        ("patches/_local/patch_probe/1.0", NotAKeyReason.NOT_A_PATCH_FILE, "1.0"),
        ("patches/_local/patch_probe/.yml", NotAKeyReason.NOT_A_SEGMENT, ""),
        ("patches/_local/patch_probe/1.0.exclusions.yml", NotAKeyReason.EXCLUSIONS_FILE, "1.0.exclusions.yml"),
        ("patches/_local//1.0.yml", NotAKeyReason.NOT_A_SEGMENT, ""),
        ("patches/_local/../1.0.yml", NotAKeyReason.NOT_A_SEGMENT, ".."),
        (
            "patches/owner1/repo_a/patch_probe/1.0/@0123456789ab.yaml",
            NotAKeyReason.NOT_A_PATCH_FILE,
            "@0123456789ab.yaml",
        ),
        ("patches/owner1/repo_a/patch_probe/1.0/@0123456789AB.yml", NotAKeyReason.OVERRIDE_NAME, "@0123456789AB.yml"),
        ("patches/owner1/repo_a/patch_probe/1.0/x/@0123456789ab.yml", NotAKeyReason.OVERRIDE_NAME, "x"),
        (
            "patches/owner1/repo_a/patch_probe/1.0/@0123456789ab.yml/x.yml",
            NotAKeyReason.WRONG_DEPTH,
            "@0123456789ab.yml",
        ),
        ("patches/_lost_and_found/repo_a/patch_probe/1.0.yml", NotAKeyReason.LOST_AND_FOUND, "_lost_and_found"),
        ("patches/owner1/repo_a/patch_probe/.v/@x.yml", NotAKeyReason.NOT_A_SEGMENT, ".v"),
        ("patches/_local/__x/1.0/@0123456789ab.yml", NotAKeyReason.BUNDLED_TOOL, "__x"),
        ("patches/_local/patch_probe/1.0.yml/@0123456789ab.yml", NotAKeyReason.LOCAL_OVERRIDE, "1.0.yml"),
    ],
)
def test_key_info_for_path_says_why_a_path_has_no_key(rel: str, reason: NotAKeyReason, name: Optional[str]) -> None:
    info = key_info_for_path(rel)
    assert info == PathKeyInfo(reason=reason, name=name)
    assert key_for_path(rel) is None


def test_key_info_for_path_results() -> None:
    info = key_info_for_path(f"patches/owner1/repo_a/patch_probe/1.0/@{FULL_CHANGESET}.yml")
    assert (info.key, info.changeset, info.reason, info.name) == (
        ("owner1", "repo_a", "patch_probe", "1.0"),
        FULL_CHANGESET,
        None,
        None,
    )
    assert hash(info) == hash(key_info_for_path(f"patches/owner1/repo_a/patch_probe/1.0/@{FULL_CHANGESET}.yml"))
    assert isinstance(info.key, tuple)
    assert str(NotAKeyReason.BUNDLED_TOOL) == f"{NotAKeyReason.BUNDLED_TOOL}" == "bundled_tool"


# --- the collection digest ---


def test_collection_files_digest_formula() -> None:
    # sha256(b"patches/_local/a/1.0.yml\0" + 32 zero bytes + b"patches/o/r/t/1.0.yml\0" + b"\0codes.yml\0" + b"ab" * 32),
    # the files in path order and the unreadable one without content bytes
    files = [("patches/o/r/t/1.0.yml", None), ("patches/_local/a/1.0.yml", "00" * 32)]
    digest = "bdccae440060ba5b440ecd1974a1440c6ff040da8f05378450271a919c80f446"
    assert collection_files_digest(files, "ab" * 32) == digest
    # an empty collection without codes.yml: sha256(b"\0codes.yml\0")
    empty = "3cdf5e50bc4c4f27dbd2df1721951116ebff412b0a5208d09a67595d7c7055d5"
    assert collection_files_digest([], "") == empty


def test_collection_digest_is_galaxys(tmp_path: Path) -> None:
    root = write_collection(
        tmp_path / "c",
        {"_local/patch_probe/1.0.yml": WALK_DOC, "owner1/repo_a/patch_probe/1.0.yml": WALK_DOC, "README.md": "x"},
        codes={"partial_fix": {"level": "must_fix", "actions": ["upgrade"], "message": "m"}},
    )
    collection = PatchCollection(str(root))
    files = [(rel, hashlib.sha256((root / rel).read_bytes()).hexdigest()) for rel in collection.paths()]
    codes_sha256 = hashlib.sha256((root / "codes.yml").read_bytes()).hexdigest()
    assert collection_digest(str(root)) == collection.digest == collection_files_digest(files, codes_sha256)
    # a collection writing the digest into its collection.yml keeps it
    metadata = yaml.safe_load((root / "collection.yml").read_text())
    (root / "collection.yml").write_text(yaml.safe_dump({**metadata, "digest": collection.digest}))
    assert collection_digest(str(root)) == collection.digest


@pytest.mark.parametrize("collection", sorted(GUARD_FIXTURES.iterdir()), ids=lambda p: p.name)
def test_collection_digest_of_galaxys_fixtures(collection: Path) -> None:
    assert collection_digest(str(collection)) == PatchCollection(str(collection)).digest


def test_collection_digest_of_an_unusable_collection_raises(tmp_path: Path) -> None:
    with pytest.raises(CollectionError):
        collection_digest(str(write_collection(tmp_path / "c", {}, format_version=2)))


# --- checks with what they matched ---

REGEX = (("type", "regex"),)
NEGATED_REGEX = (("type", "regex"), ("negate", "true"))
LABEL_VALIDATOR_PATH = "/tool/inputs/param[1]/validator"
NOTE_VALIDATOR_PATH = "/tool/inputs/param[2]/validator"
FLIPPED_VALIDATOR_PATH = "/tool/inputs/param[4]/validator"


def evaluate(kind: str, tool: str = CHECK_TOOL, **body: Optional[str]) -> CheckEvaluation:
    return evaluate_check(etree.fromstring(tool), make_check(kind, **body))


def test_an_absent_check_fails_on_the_elements_its_pattern_matches() -> None:
    evaluation = evaluate("absent", path=".//param/validator", pattern=r"\[a-z ?\]")
    assert not evaluation.passed
    assert evaluation.hits == (
        CheckHit(
            path=LABEL_VALIDATOR_PATH, tag="validator", attributes=REGEX, text="^[a-z]+$", match="[a-z]", span=(1, 6)
        ),
        CheckHit(
            path=NOTE_VALIDATOR_PATH, tag="validator", attributes=REGEX, text="^[a-z ]+$", match="[a-z ]", span=(1, 7)
        ),
        # absent checks count negated elements
        CheckHit(
            path=FLIPPED_VALIDATOR_PATH,
            tag="validator",
            attributes=NEGATED_REGEX,
            text="^[a-z]+$",
            match="[a-z]",
            span=(1, 6),
        ),
    )
    assert evaluation.unmatched_within == ()


def test_an_absent_check_passes_without_hits() -> None:
    assert evaluate("absent", path="command", pattern="rm ") == CheckEvaluation(
        passed=True, hits=(), unmatched_within=()
    )
    assert evaluate("absent", path=".//param[@name='missing']") == CheckEvaluation(
        passed=True, hits=(), unmatched_within=()
    )


def test_an_absent_check_without_a_pattern_fails_on_every_element_it_selects() -> None:
    evaluation = evaluate("absent", path=".//param[@name='bare']")
    assert not evaluation.passed
    bare = (("name", "bare"), ("type", "text"), ("value", "x"))
    assert evaluation.hits == (CheckHit(path="/tool/inputs/param[3]", tag="param", attributes=bare, text=""),)
    root = evaluate("absent", path=".")
    assert [(hit.path, hit.tag) for hit in root.hits] == [("/tool", "tool")]
    assert root.hits[0].attributes == (("id", "check_probe"), ("name", "Check Probe"), ("version", "1.0"))
    assert root.hits[0].match is None and root.hits[0].span is None


def test_a_present_check_passes_on_the_elements_it_counts() -> None:
    evaluation = evaluate("present", path=".//param/validator", pattern=r"\[a-z\]")
    assert evaluation.passed
    # the negated validator doesn't count
    assert evaluation.hits == (
        CheckHit(
            path=LABEL_VALIDATOR_PATH, tag="validator", attributes=REGEX, text="^[a-z]+$", match="[a-z]", span=(1, 6)
        ),
    )
    without_pattern = evaluate("present", path=".//param/validator")
    assert [hit.path for hit in without_pattern.hits] == [LABEL_VALIDATOR_PATH, NOTE_VALIDATOR_PATH]
    assert {(hit.match, hit.span, hit.within) for hit in without_pattern.hits} == {(None, None, None)}


def test_a_present_check_fails_without_hits() -> None:
    assert evaluate("present", path=LABEL_VALIDATOR, pattern=r"\[0-9\]") == CheckEvaluation(
        passed=False, hits=(), unmatched_within=()
    )
    assert evaluate("present", path=".//param[@name='flipped']/validator") == CheckEvaluation(
        passed=False, hits=(), unmatched_within=()
    )


def test_a_present_check_within_has_hits_per_within_element() -> None:
    tool = CHECK_TOOL.replace(' negate="true"', "")
    evaluation = evaluate("present", tool, within=".//param[validator]", path="validator", pattern=r"\[a-z\]")
    # the note's validator reads [a-z ], so it has no hit and fails the check
    assert not evaluation.passed
    assert evaluation.hits == (
        CheckHit(
            path=LABEL_VALIDATOR_PATH,
            tag="validator",
            attributes=REGEX,
            text="^[a-z]+$",
            match="[a-z]",
            span=(1, 6),
            within="/tool/inputs/param[1]",
        ),
        CheckHit(
            path=FLIPPED_VALIDATOR_PATH,
            tag="validator",
            attributes=REGEX,
            text="^[a-z]+$",
            match="[a-z]",
            span=(1, 6),
            within="/tool/inputs/param[4]",
        ),
    )
    assert evaluation.unmatched_within == (
        UnmatchedElement(
            path="/tool/inputs/param[2]", tag="param", attributes=(("name", "note"), ("type", "text"), ("value", "x"))
        ),
    )
    passing = evaluate("present", tool, within=".//param[validator]", path="validator")
    assert passing.passed and passing.unmatched_within == ()
    assert [(hit.within, hit.path) for hit in passing.hits] == [
        ("/tool/inputs/param[1]", LABEL_VALIDATOR_PATH),
        ("/tool/inputs/param[2]", NOTE_VALIDATOR_PATH),
        ("/tool/inputs/param[4]", FLIPPED_VALIDATOR_PATH),
    ]


def test_a_present_check_within_a_negated_element() -> None:
    evaluation = evaluate("present", within=".//param[validator]", path="validator")
    assert not evaluation.passed
    assert evaluation.unmatched_within == (
        UnmatchedElement(
            path="/tool/inputs/param[4]",
            tag="param",
            attributes=(("name", "flipped"), ("type", "text"), ("value", "x")),
        ),
    )
    assert [hit.within for hit in evaluation.hits] == ["/tool/inputs/param[1]", "/tool/inputs/param[2]"]


def test_an_unmatched_within_element_names_its_tag_and_attributes_as_lxml_gives_them() -> None:
    tool = (
        '<tool xmlns:x="urn:x"><inputs><x:param name="a" x:hint="h"/><param name="b"><option/></param></inputs>'
        "<command>echo</command></tool>"
    )
    evaluation = evaluate("present", tool, within="inputs/*", path="option")
    assert not evaluation.passed
    assert evaluation.unmatched_within == (
        UnmatchedElement(
            path="/tool/inputs/x:param", tag="{urn:x}param", attributes=(("name", "a"), ("{urn:x}hint", "h"))
        ),
    )
    assert [hit.within for hit in evaluation.hits] == ["/tool/inputs/param"]
    # frozen, and hashes
    assert (
        len(
            {
                *evaluation.unmatched_within,
                *evaluate("present", tool, within="inputs/*", path="option").unmatched_within,
            }
        )
        == 1
    )
    with pytest.raises(FrozenInstanceError):
        evaluation.unmatched_within[0].tag = "param"  # type: ignore[misc]


def test_hits_and_unmatched_within_elements_hold_the_elements_of_the_evaluated_tree() -> None:
    root = etree.fromstring(CHECK_TOOL)
    evaluation = evaluate_check(root, make_check("present", within=".//param[validator]", path="validator"))
    absent = evaluate_check(root, make_check("absent", path=".//param/validator", pattern=r"\[a-z ?\]"))
    found: List[Union[CheckHit, UnmatchedElement]] = [*evaluation.hits, *evaluation.unmatched_within, *absent.hits]
    assert len(found) == 6
    for item in found:
        # the element itself, not a copy: the one at its path in the tree the check was evaluated on
        assert item.element is not None
        at_path = root.getroottree().xpath(item.path)
        assert isinstance(at_path, list) and item.element is at_path[0]
        assert item.element.getroottree().getroot() is root
        assert (item.element.tag, tuple(item.element.attrib.items())) == (item.tag, item.attributes)
    (unmatched,) = evaluation.unmatched_within
    assert unmatched.element is not None and unmatched.element.get("name") == "flipped"


def test_the_element_takes_no_part_in_equality_hashing_or_repr() -> None:
    first = evaluate("present", within=".//param[validator]", path="validator")
    # the same check on another copy of the tool: other elements, equal results
    second = evaluate("present", within=".//param[validator]", path="validator")
    assert first == second and hash(first) == hash(second)
    ones: List[Union[CheckHit, UnmatchedElement]] = [*first.hits, *first.unmatched_within]
    others: List[Union[CheckHit, UnmatchedElement]] = [*second.hits, *second.unmatched_within]
    for one, other in zip(ones, others):
        assert one.element is not None and other.element is not None and one.element is not other.element
        assert one == other and hash(one) == hash(other)
        assert one == replace(one, element=None) and hash(one) == hash(replace(one, element=None))
        assert "element" not in repr(one)
    assert first.hits[0] == CheckHit(
        path=LABEL_VALIDATOR_PATH, tag="validator", attributes=REGEX, text="^[a-z]+$", within="/tool/inputs/param[1]"
    )


def test_hits_hold_the_elements_of_a_patched_tree(tmp_path: Path) -> None:
    evaluation = probe_evaluation(tmp_path, security_doc(QUOTE_LABEL))
    assert evaluation.tree is not None
    root = evaluation.tree.getroot()
    (hit,) = evaluate_check(root, make_check("present", path="command", pattern="'\\$label'")).hits
    assert hit.element is root.find("command")


def test_a_present_check_within_nothing_passes_without_hits() -> None:
    assert evaluate("present", within=".//param[@name='missing']", path="validator") == CheckEvaluation(
        passed=True, hits=(), unmatched_within=()
    )


def test_a_present_check_on_the_within_element_itself() -> None:
    evaluation = evaluate("present", within=LABEL_VALIDATOR, path=".", pattern=LABEL_PATTERN)
    assert evaluation.passed
    assert evaluation.hits == (
        CheckHit(
            path=LABEL_VALIDATOR_PATH,
            tag="validator",
            attributes=REGEX,
            text="^[a-z]+$",
            match="^[a-z]+$",
            span=(0, 8),
            within=LABEL_VALIDATOR_PATH,
        ),
    )


def long_command_tool(before: int, after: int) -> str:
    return f"<tool><command>{'a' * before}echo $label{'b' * after}</command></tool>"


@pytest.mark.parametrize(
    "before,after,start",
    [
        pytest.param(10, 10, 0, id="short"),
        pytest.param(10, 1000, 0, id="match_near_the_start"),
        pytest.param(1000, 1000, 1000 - CHECK_HIT_TEXT_LENGTH // 4, id="match_in_the_middle"),
        pytest.param(1000, 10, 1021 - CHECK_HIT_TEXT_LENGTH, id="match_near_the_end"),
    ],
)
def test_a_hit_keeps_a_bounded_snippet_around_the_match(before: int, after: int, start: int) -> None:
    text = f"{'a' * before}echo $label{'b' * after}"
    (hit,) = evaluate("absent", long_command_tool(before, after), path="command", pattern=r"echo \$label").hits
    assert hit.text == text[start : start + CHECK_HIT_TEXT_LENGTH]
    assert len(hit.text) == min(len(text), CHECK_HIT_TEXT_LENGTH)
    assert hit.match == "echo $label" and hit.match in hit.text
    assert hit.span == (before, before + len("echo $label"))
    # the match itself is never cut
    long_match = evaluate("absent", long_command_tool(before, after), path="command", pattern="a*echo.*").hits[0]
    assert long_match.match == text and long_match.span == (0, len(text))


SWEEP_TOOLS = [
    CHECK_TOOL,
    CHECK_TOOL.replace(' negate="true"', ""),
    CHECK_TOOL.replace(' negate="true"', "").replace("<validator", '<validator negate="yes"'),
]
SWEEP_PATHS = [
    "command",
    ".",
    "inputs",
    ".//param",
    ".//param/validator",
    LABEL_VALIDATOR,
    ".//param[@name='bare']/validator",
    ".//param[@name='flipped']/validator",
    "validator",
    "outputs/data",
]
SWEEP_PATTERNS = [None, r"echo", r"\[a-z", r"^$", r"x", r"\$$", r"\["]
SWEEP_WITHINS = [None, ".//param", "inputs", ".//param[validator]", ".//param[@name='missing']", LABEL_VALIDATOR, "."]


def sweep_checks() -> List[PatchCheck]:
    checks = []
    for path in SWEEP_PATHS:
        for pattern in SWEEP_PATTERNS:
            for kind, within in [("absent", None), *(("present", within) for within in SWEEP_WITHINS)]:
                try:
                    checks.append(make_check(kind, path=path, pattern=pattern, within=within))
                except ValidationError:
                    pass  # a pattern on the root, refused at load
    return checks


def test_evaluate_check_agrees_with_check_passes() -> None:
    checks = sweep_checks()
    assert len(checks) > 400
    outcomes = set()
    for tool in SWEEP_TOOLS:
        root = etree.fromstring(tool)
        for check in checks:
            evaluation = evaluate_check(root, check)
            assert evaluation.passed is check_passes(root, check), check
            outcomes.add((check.absent is not None, evaluation.passed, bool(evaluation.hits)))
            body = check.body
            if check.absent is not None:
                assert evaluation.passed is not bool(evaluation.hits)
            elif check.present is not None and check.present.within is not None:
                assert evaluation.passed is not bool(evaluation.unmatched_within)
            else:
                assert evaluation.passed is bool(evaluation.hits)
            for hit in evaluation.hits:
                element = root.getroottree().find(hit.path.replace("/tool", ".", 1))
                assert element is not None
                assert (hit.tag, hit.attributes) == (element.tag, tuple(element.attrib.items()))
                assert (hit.match is None) is (body.pattern is None)
    # each kind both passes and fails, with and without hits where it can
    assert outcomes == {
        (True, True, False),
        (True, False, True),
        (False, True, True),
        (False, True, False),
        (False, False, False),
        (False, False, True),
    }


def test_failed_checks_follow_evaluate_check() -> None:
    checks = sweep_checks()
    root = etree.fromstring(CHECK_TOOL)
    assert failed_checks(root, checks) == [
        check.body.reason for check in checks if not evaluate_check(root, check).passed
    ]


# within elements without children under the path stop check_passes before one where lxml raises
LAZY_TOOL = '<tool><inputs><param name="a"/></inputs><outputs><data><filter/></data></outputs></tool>'


def test_check_passes_stops_at_the_first_element_that_decides(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(patch_checks, "_unevaluable", set())
    check = unvalidated_check("present", within="*", path="* x")
    root = etree.fromstring(LAZY_TOOL)
    # inputs has no hit, so check_passes stops there, as it did before evaluate_check; evaluate_check reads on
    assert check_passes(root, check) is False
    with pytest.raises(ValueError, match="Empty tag name"):
        evaluate_check(root, check)
    with caplog.at_level(logging.WARNING, logger="galaxy.tool_util.patches"):
        assert failed_checks(root, [check]) == ["r"]
    assert not [r for r in caplog.records if "can't be evaluated" in r.getMessage()]


def test_evaluate_check_raises_what_lxml_raises() -> None:
    check = unvalidated_check("absent", path="inputs/param x", pattern="x")
    root = etree.fromstring(CHECK_TOOL)
    with pytest.raises(ValueError):
        evaluate_check(root, check)
    with pytest.raises(ValueError):
        check_passes(root, check)


# --- parameter models ---

MODEL_TOOL = """<tool id="model_probe" name="Model Probe" version="1.0" profile="23.0">
    <command>echo $a</command>
    <inputs>%s</inputs>
</tool>
"""
INTEGER_A = '<param name="a" type="integer" value="1"/>'
# the parameter model of a tool with this param can't be built
UNBUILDABLE_A = '<param name="a" type="integer" value="one"/>'


def model_tree(inputs: str) -> Any:
    return etree.ElementTree(etree.fromstring(MODEL_TOOL % inputs))


@pytest.mark.parametrize(
    "before,after,comparison",
    [
        pytest.param(INTEGER_A, INTEGER_A, "same", id="same_inputs"),
        pytest.param(
            INTEGER_A,
            '<param name="a" type="integer" value="1"><validator type="in_range" min="0"/></param>',
            "same",
            id="validator_added",
        ),
        pytest.param(
            '<param name="t" type="text"><sanitizer invalid_char=""/></param>',
            '<param name="t" type="text"/>',
            "same",
            id="sanitizer_removed",
        ),
        pytest.param(INTEGER_A, '<param name="a" type="text" value="1"/>', "changed", id="type_changed"),
        pytest.param(INTEGER_A, INTEGER_A + '<param name="b" type="integer" value="2"/>', "changed", id="param_added"),
        pytest.param(INTEGER_A, UNBUILDABLE_A, "changed", id="patched_model_unbuildable"),
        pytest.param(UNBUILDABLE_A, INTEGER_A, "unknown", id="unpatched_model_unbuildable"),
        pytest.param(UNBUILDABLE_A, UNBUILDABLE_A + "<!-- x -->", "unknown", id="neither_buildable"),
        # unchanged inputs aren't built at all
        pytest.param(UNBUILDABLE_A, UNBUILDABLE_A, "same", id="unbuildable_but_unchanged"),
    ],
)
def test_compare_parameter_models(before: str, after: str, comparison: str) -> None:
    result = compare_parameter_models(model_tree(before), model_tree(after))
    assert result is ParameterModelComparison(comparison)
    assert result == comparison
    assert parameter_model_changed(model_tree(before), model_tree(after)) is (comparison == "changed")


RETYPE_B = {
    "replace_element": {
        "path": ".//param[@name='b']",
        "old": '<param name="b" type="integer" value="2"/>',
        "new": '<param name="b" type="text" value="2"/>',
        "occurrences": 1,
    }
}


def test_an_unknown_parameter_model_reads_as_unchanged_when_ops_apply(tmp_path: Path) -> None:
    probe = write_tool(tmp_path / "probe.xml")
    unbuildable = write_tool(tmp_path / "unbuildable.xml", PROBE_TOOL.replace(INTEGER_A, UNBUILDABLE_A))
    retype = RETYPE_B
    assert run(probe, retype).detail == "parameter model changed"
    result = run(unbuildable, retype)
    assert result.tree is not None
    assert compare_parameter_models(unbuildable.xml_tree, result.tree) is ParameterModelComparison.UNKNOWN
    assert result.state == "applied"
    assert result.parameter_model is ParameterModelComparison.UNKNOWN


@pytest.mark.parametrize(
    "ops,tool,state,comparison",
    [
        pytest.param([QUOTE_LABEL], PROBE_TOOL, "applied", "same", id="applied_outside_inputs"),
        pytest.param([ROUND_TRIP_OPS["add_element"]], PROBE_TOOL, "applied", "same", id="applied_validator"),
        pytest.param(
            [RETYPE_B], PROBE_TOOL.replace(INTEGER_A, UNBUILDABLE_A), "applied", "unknown", id="applied_unknown"
        ),
        pytest.param([RETYPE_B], PROBE_TOOL, "mismatch", "changed", id="parameter_model_changed"),
        pytest.param(
            [QUOTE_LABEL], PROBE_TOOL.replace("echo $label", "echo '$label'"), "already_applied", None, id="already"
        ),
        pytest.param([text_op("echo $label |", "x")], PROBE_TOOL, "mismatch", None, id="another_mismatch"),
    ],
)
def test_a_unit_result_carries_its_parameter_model_comparison(
    tmp_path: Path, ops: List[Dict[str, Any]], tool: str, state: str, comparison: Optional[str]
) -> None:
    probe = write_tool(tmp_path / "probe.xml", tool)
    result = run(probe, *ops)
    assert result.state == state
    if comparison is None:
        assert result.parameter_model is None
        return
    assert result.parameter_model is ParameterModelComparison(comparison)
    if result.tree is not None:
        assert compare_parameter_models(probe.xml_tree, result.tree) is result.parameter_model


def test_evaluate_patch_file_units_carry_their_parameter_model_comparison(tmp_path: Path) -> None:
    applied = probe_evaluation(tmp_path, security_doc(QUOTE_LABEL))
    assert [u.result.parameter_model if u.result else None for u in applied.units] == ["same"]
    retyped = probe_evaluation(tmp_path / "retyped", security_doc(RETYPE_B))
    (unit,) = retyped.units
    assert unit.result is not None and unit.result.parameter_model is ParameterModelComparison.CHANGED
    assert retyped.states[0].detail == "parameter model changed"


def test_param_model_unknown_is_ignored_at_load(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """``param_model: unknown`` is the collections' own metadata: Galaxy doesn't read it, names it as ignored, and
    still compares the parameter models."""
    retype_a = {
        "replace_element": {
            "path": ".//param[@name='a']",
            "old": '<param name="a" type="integer" value="1"/>',
            "new": '<param name="a" type="text" value="1"/>',
            "occurrences": 1,
        }
    }
    doc = security_doc(retype_a, param_model="unknown")
    validation = validate_patch_data(doc)
    assert validation.patch is not None and validation.problems == ()
    assert validation.ignored == ("param_model",)
    assert "param_model" not in PatchFile.model_fields
    root = write_collection(tmp_path / "c", {LOCAL_PROBE: doc})
    with caplog.at_level(logging.WARNING, logger="galaxy.tool_util.patches"):
        tool = load_db(root).apply_patches(write_tool(tmp_path / "tools" / "probe.xml"))
    (state,) = patch_states(tool)
    assert (state.state, state.detail) == ("mismatch", "parameter model changed")
    assert ignored_warnings(caplog) == [("WARNING", ignored_line(f"patches/{LOCAL_PROBE}", "param_model"))]


# --- mismatch reasons ---

RETYPE_A = {
    "replace_element": {
        "path": ".//param[@name='a']",
        "old": '<param name="a" type="integer" value="1"/>',
        "new": '<param name="a" type="text" value="1"/>',
        "occurrences": 1,
    }
}
SANITIZER_GROWS = [
    {
        "add_element": {
            "parent": ".//param[@name='label']/sanitizer",
            "new": '<mapping initial="none"/>',
            "occurrences": 1,
        }
    },
    {
        "replace_element": {
            "path": ".//param[@name='label']/sanitizer/*",
            "old": '<valid initial="string.ascii_letters"/>',
            "new": '<valid initial="string.digits"/>',
            "occurrences": 1,
        }
    },
]
UNQUOTE = text_op("cat -- '$input1'", "cat '$input1'")
NO_ANCHOR = text_op("echo $label |", "echo '$label' |")
MISMATCHES = {
    "neither": (
        [NO_ANCHOR],
        UnitMismatch(MismatchReason.OP_DOES_NOT_APPLY, op_index=0, classifications=("neither",)),
        "op 0: neither",
    ),
    "wrong_count": (
        [QUOTE_LABEL, text_op("cat '$input1'", "cat -- '$input1'", occurrences=2)],
        UnitMismatch(MismatchReason.OP_DOES_NOT_APPLY, op_index=1, classifications=("pre", "neither")),
        "op 0: pre, op 1: neither",
    ),
    "partly_applied": (
        [QUOTE_LABEL, UNQUOTE],
        UnitMismatch(MismatchReason.OP_DOES_NOT_APPLY, op_index=1, classifications=("pre", "post")),
        "op 0: pre, op 1: post",
    ),
    "neither_beats_applied": (
        [UNQUOTE, QUOTE_LABEL, NO_ANCHOR],
        UnitMismatch(MismatchReason.OP_DOES_NOT_APPLY, op_index=2, classifications=("post", "pre", "neither")),
        "op 0: post, op 1: pre, op 2: neither",
    ),
    "no_longer_applies": (
        [QUOTE_LABEL, text_op("$label >>", "${label} >>")],
        UnitMismatch(MismatchReason.NO_LONGER_APPLIES, op_index=1),
        "op 1 no longer applies after the earlier ops",
    ),
    "not_idempotent": (
        # the second op rewrites the first one's new text
        [QUOTE_LABEL, text_op("echo", "printf")],
        UnitMismatch(MismatchReason.NOT_IDEMPOTENT, op_index=0),
        "op 0 is not idempotent",
    ),
    "selector_count_changed": (
        SANITIZER_GROWS,
        UnitMismatch(MismatchReason.SELECTOR_COUNT_CHANGED, op_index=1, matched_before=1, matched_after=2),
        "op 1 selector matched 1 elements before and 2 after",
    ),
    "parameter_model_changed": (
        [RETYPE_A],
        UnitMismatch(MismatchReason.PARAMETER_MODEL_CHANGED),
        "parameter model changed",
    ),
}

# A removal of ";" whose path selects an element other than ";", before the removal or once applied: (tool, the op,
# its classification on the tool, every rule the unit breaks, detail, what the path selects in the tool as lxml's
# getpath writes it, how many elements it selects once the op applied). It reads as applied only when the path
# selects nothing.
SANITIZER_ADD = "/tool/inputs/param[2]/sanitizer/valid/add"
REMOVE_SEMICOLON = remove_op(LABEL_ADD)
REMOVE_THE_FIRST_ADD = remove_op(f"{LABEL_ADD}[1]")
NOT_IDEMPOTENT_OP_0 = UnitMismatch(MismatchReason.NOT_IDEMPOTENT, op_index=0)
REMOVALS = {
    # the tool's ";" was edited: not the element to remove, and not gone either
    "drifted": (
        SEMICOLON_TOOL.replace(SEMICOLON, DRIFTED_SEMICOLON),
        REMOVE_SEMICOLON,
        "neither",
        (UnitMismatch(MismatchReason.OP_DOES_NOT_APPLY, op_index=0, classifications=("neither",)),),
        "op 0: neither",
        (SANITIZER_ADD,),
        None,
    ),
    # the path also selects the sibling "|", which it still selects once ";" is removed
    "broad_path": (
        SEMICOLON_AND_PIPE_TOOL,
        REMOVE_SEMICOLON,
        "pre",
        (NOT_IDEMPOTENT_OP_0,),
        STILL_SELECTS_ONE,
        (f"{SANITIZER_ADD}[1]", f"{SANITIZER_ADD}[2]"),
        1,
    ),
    # the detail counts every element the path still selects
    "broad_path_two_siblings": (
        SEMICOLON_AND_PIPE_TOOL.replace(PIPE, PIPE + '<add value="&amp;"/>'),
        REMOVE_SEMICOLON,
        "pre",
        (NOT_IDEMPOTENT_OP_0,),
        "op 0 is not idempotent: its path still selects 2 element(s) once applied",
        (f"{SANITIZER_ADD}[1]", f"{SANITIZER_ADD}[2]", f"{SANITIZER_ADD}[3]"),
        2,
    ),
    # a positional path selects exactly ";" before the removal, but its next sibling "|" once applied; so it also
    # selects one element after, where a removal of one should leave none
    "positional_path": (
        SEMICOLON_AND_PIPE_TOOL,
        REMOVE_THE_FIRST_ADD,
        "pre",
        (
            NOT_IDEMPOTENT_OP_0,
            UnitMismatch(MismatchReason.SELECTOR_COUNT_CHANGED, op_index=0, matched_before=1, matched_after=1),
        ),
        STILL_SELECTS_ONE,
        (f"{SANITIZER_ADD}[1]",),
        1,
    ),
}


@pytest.mark.parametrize("ops,mismatch,detail", MISMATCHES.values(), ids=MISMATCHES.keys())
def test_every_mismatch_has_its_reason(
    tmp_path: Path, ops: List[Dict[str, Any]], mismatch: UnitMismatch, detail: str
) -> None:
    result = run(write_tool(tmp_path / "probe.xml"), *ops)
    assert (result.state, result.tree) == ("mismatch", None)
    assert result.mismatch == mismatch
    assert result.detail == detail


@pytest.mark.parametrize(
    "tool,op,classification,mismatches,detail,matched,matched_after", REMOVALS.values(), ids=REMOVALS.keys()
)
def test_a_removal_whose_path_selects_another_element_is_a_mismatch(
    tmp_path: Path,
    tool: str,
    op: Dict[str, Any],
    classification: str,
    mismatches: Tuple[UnitMismatch, ...],
    detail: str,
    matched: Tuple[str, ...],
    matched_after: Optional[int],
) -> None:
    doc = security_doc(op)
    evaluation = probe_evaluation(tmp_path, doc, tool)
    (state,) = evaluation.states
    assert (state.state, state.detail, evaluation.tree) == ("mismatch", detail, None)
    assert state.advisory is not None and state.advisory.code == "revision_mismatch"
    (unit,) = evaluation.units
    assert unit.result is not None
    assert (unit.result.mismatch, unit.result.mismatches) == (mismatches[0], mismatches)
    # the same unit from evaluate_ops
    tree = xml_source(tmp_path / "tools" / "probe.xml").xml_tree
    ops = evaluate_file_ops(PatchFile.model_validate(doc), tree, tool_dir=str(tmp_path / "tools"))
    assert [unit_outcome(u) for u in ops.units] == [unit_outcome(unit)]
    # classify_and_apply applies a broad or positional path's op, which leaves elements for the path to select: as
    # many as a not_idempotent detail says
    (applied,) = classify_and_apply(tree, bodies_of(op)).ops
    assert (applied.classification, applied.matched, applied.matched_after) == (classification, matched, matched_after)
    if mismatches[0].reason is MismatchReason.NOT_IDEMPOTENT:
        assert detail == f"op 0 is not idempotent: its path still selects {matched_after} element(s) once applied"
    # without every_rule, the first rule broken only
    first = evaluate_unit(tree, bodies_of(op))
    assert (first.detail, first.mismatches) == (detail, mismatches[:1])


def test_a_mismatch_names_the_classification_of_its_op() -> None:
    partly = MISMATCHES["partly_applied"][1]
    assert partly.classification == "post"
    assert MISMATCHES["neither_beats_applied"][1].classification == "neither"
    assert MISMATCHES["no_longer_applies"][1].classification is None
    assert MISMATCHES["parameter_model_changed"][1].classification is None


def test_mismatch_reasons_are_strings() -> None:
    assert [reason.value for reason in MismatchReason] == [
        "op_does_not_apply",
        "no_longer_applies",
        "not_idempotent",
        "selector_count_changed",
        "parameter_model_changed",
        "script_guard",
        "undoes_earlier_unit",
    ]
    assert isinstance(MismatchReason.SCRIPT_GUARD, str)
    assert f"{MismatchReason.SCRIPT_GUARD.value}" == "script_guard"
    assert MismatchReason("not_idempotent") is MismatchReason.NOT_IDEMPOTENT


def detail_of(mismatch: UnitMismatch) -> str:
    """The detail text evaluate_unit writes, rebuilt from the mismatch alone. Not for a remove_element op that is not
    idempotent, whose detail also counts what its path still selects (REMOVALS)."""
    i = mismatch.op_index
    if mismatch.reason is MismatchReason.OP_DOES_NOT_APPLY:
        return ", ".join(f"op {n}: {c}" for n, c in enumerate(mismatch.classifications))
    if mismatch.reason is MismatchReason.NO_LONGER_APPLIES:
        return f"op {i} no longer applies after the earlier ops"
    if mismatch.reason is MismatchReason.NOT_IDEMPOTENT:
        return f"op {i} is not idempotent"
    if mismatch.reason is MismatchReason.SELECTOR_COUNT_CHANGED:
        return f"op {i} selector matched {mismatch.matched_before} elements before and {mismatch.matched_after} after"
    if mismatch.reason is MismatchReason.UNDOES_EARLIER_UNIT:
        return f"undoes the earlier {mismatch.earlier_unit} unit's op {mismatch.earlier_op_index}: {mismatch.classification}"
    assert mismatch.reason is MismatchReason.PARAMETER_MODEL_CHANGED
    return "parameter model changed"


def undoing_op(tree: Any, bodies: List[Any], undone: Any) -> Optional[int]:
    """The op of ``bodies`` that undid the earlier op ``undone``, worked out from the trees classify_and_apply gives
    for each prefix of the ops: the last op after which ``undone`` stops reading as applied."""
    holds = [
        classify(classify_and_apply(tree, bodies[:n]).tree.getroot(), undone) == "post" for n in range(len(bodies) + 1)
    ]
    breaks = [i for i in range(len(bodies)) if holds[i] and not holds[i + 1]]
    return breaks[-1] if breaks else None


def test_every_mismatch_detail_follows_from_its_reason(tmp_path: Path) -> None:
    """Over every pair of the ops above, on the probe and on the probe with each op applied (that op then an earlier
    unit): a unit mismatches exactly when it has a UnitMismatch, whose fields give its detail."""
    ops = [
        *ROUND_TRIP_OPS.values(),
        QUOTE_LABEL,
        UNQUOTE,
        NO_ANCHOR,
        RETYPE_A,
        text_op("echo", "printf"),
        text_op("$label >>", "${label} >>"),
        text_op("echo '$label' >>", "echo $label >>"),
        *SANITIZER_GROWS,
    ]
    probe = write_tool(tmp_path / "probe.xml")
    trees: List[Tuple[Any, Tuple[EarlierUnit, ...]]] = [(probe.xml_tree, ())]
    for op in ops:
        applied = run(probe, op)
        if applied.tree is not None:
            trees.append((applied.tree, (EarlierUnit("first", (PatchOp.model_validate(op).body,)),)))
    reasons: Set[Union[MismatchReason, str]] = set()
    for tree, earlier in trees:
        for first in ops:
            for second in ops:
                bodies = [PatchOp.model_validate(op).body for op in (first, second)]
                result = evaluate_unit(tree, bodies, earlier)
                assert (result.state == "mismatch") is (result.mismatch is not None)
                every = evaluate_unit(tree, bodies, earlier, every_rule=True)
                assert (every.state, every.detail, every.mismatch) == (result.state, result.detail, result.mismatch)
                assert result.mismatches == ((result.mismatch,) if result.mismatch else ())
                assert every.mismatches[:1] == result.mismatches
                assert len(set(every.mismatches)) == len(every.mismatches)
                for mismatch in every.mismatches:
                    detail_of(mismatch)
                    if mismatch.reason is MismatchReason.UNDOES_EARLIER_UNIT:
                        assert mismatch.earlier_op_index is not None
                        undone = earlier[0].bodies[mismatch.earlier_op_index]
                        assert mismatch.op_index == undoing_op(tree, bodies, undone)
                if len(every.mismatches) > 1:
                    reasons.add("several")
                if result.mismatch is None:
                    continue
                reasons.add(result.mismatch.reason)
                assert result.detail == detail_of(result.mismatch)
                classes = result.mismatch.classifications
                if result.mismatch.reason is MismatchReason.OP_DOES_NOT_APPLY:
                    i = result.mismatch.op_index
                    assert i is not None
                    first_neither = classes.index("neither") if "neither" in classes else None
                    assert i == (first_neither if first_neither is not None else classes.index("post"))
                elif result.mismatch.reason is MismatchReason.UNDOES_EARLIER_UNIT:
                    assert result.mismatch.earlier_unit == "first"
                    assert result.mismatch.earlier_op_index is not None
                    assert result.mismatch.op_index is not None
                    assert len(classes) == len(earlier[0].bodies)
                    # the earlier op no longer reads as applied; what its selector matches doesn't count
                    assert result.mismatch.classification != "post"
                    assert (result.mismatch.matched_before, result.mismatch.matched_after) == (None, None)
                else:
                    assert classes == ()
    assert reasons == {*MismatchReason, "several"} - {MismatchReason.SCRIPT_GUARD}


UNDOES_THE_SECURITY_UNIT = {
    "classification": (
        [text_op("cat", "cat -"), replace_label_param(DIGITS, LETTERS)],
        UnitMismatch(
            MismatchReason.UNDOES_EARLIER_UNIT,
            op_index=1,
            classifications=("post", "pre"),
            earlier_unit="security",
            earlier_op_index=1,
        ),
        "undoes the earlier security unit's op 1: pre",
    ),
    "neither": (
        [text_op("echo '$label' >>", "printf '%s' $label >>")],
        UnitMismatch(
            MismatchReason.UNDOES_EARLIER_UNIT,
            op_index=0,
            classifications=("neither", "post"),
            earlier_unit="security",
            earlier_op_index=0,
        ),
        "undoes the earlier security unit's op 0: neither",
    ),
}
SANITIZER_DIGITS = {
    "replace_element": {**DIGITS_VALID["replace_element"], "path": SANITIZER_GROWS[1]["replace_element"]["path"]}
}


@pytest.mark.parametrize(
    "compat,mismatch,detail", UNDOES_THE_SECURITY_UNIT.values(), ids=UNDOES_THE_SECURITY_UNIT.keys()
)
def test_a_unit_that_undoes_an_earlier_one_names_its_unit_and_op(
    tmp_path: Path, compat: List[Dict[str, Any]], mismatch: UnitMismatch, detail: str
) -> None:
    security = [QUOTE_LABEL, SANITIZER_DIGITS]
    doc = security_and_compat_doc(security, compat)
    evaluation = probe_evaluation(tmp_path, doc)
    assert [(u.kind, u.result.state if u.result else None) for u in evaluation.units] == [
        ("security", "applied"),
        ("compat", "mismatch"),
    ]
    result = evaluation.units[1].result
    assert result is not None
    assert (result.mismatch, result.detail) == (mismatch, detail)
    assert result.detail == detail_of(mismatch) == evaluation.states[1].detail
    # earlier_unit names one of the file's units, and earlier_op_index one of that unit's ops; op_index names the
    # compat unit's op that undid it
    assert result.mismatch is not None and result.mismatch.op_index is not None
    assert doc["ops"][evaluation.units[1].ops[result.mismatch.op_index]] == {
        **compat[result.mismatch.op_index],
        "kind": "compat",
    }
    (earlier,) = [u for u in evaluation.units if u.kind == mismatch.earlier_unit]
    i = mismatch.earlier_op_index
    assert i is not None
    assert doc["ops"][earlier.ops[i]] == {**security[i], "kind": "security"}


def test_a_later_unit_may_change_what_an_earlier_selector_matches(tmp_path: Path) -> None:
    """The compat unit adds a mapping beside the security unit's valid element, which the security op's selector
    also matches; the security op still reads as applied, so that is no undo."""
    doc = security_and_compat_doc([QUOTE_LABEL, SANITIZER_DIGITS], [SANITIZER_GROWS[0]])
    evaluation = probe_evaluation(tmp_path, doc)
    assert [(u.kind, u.result.state if u.result else None) for u in evaluation.units] == [
        ("security", "applied"),
        ("compat", "applied"),
    ]
    assert [s.state for s in evaluation.states] == ["applied", "applied"]


def test_evaluate_unit_names_the_earlier_unit_it_undoes(tmp_path: Path) -> None:
    probe = write_tool(tmp_path / "probe.xml")
    first = [PatchOp.model_validate(op).body for op in (QUOTE_LABEL, DIGITS_VALID)]
    applied = evaluate_unit(probe.xml_tree, first)
    assert applied.tree is not None
    earlier = [EarlierUnit("one", ()), EarlierUnit("two", tuple(first))]
    undo = PatchOp.model_validate(text_op("echo '$label' >>", "echo $label >>")).body
    result = evaluate_unit(applied.tree, [undo], earlier)
    assert result.mismatch == UnitMismatch(
        MismatchReason.UNDOES_EARLIER_UNIT,
        op_index=0,
        classifications=("pre", "post"),
        earlier_unit="two",
        earlier_op_index=0,
    )
    assert result.mismatch.classification == "pre"


# --- the op that undid an earlier one ---

# take QUOTE_LABEL's change out (the earlier op then reads as applying again), or alter it (reads as neither)
UNQUOTE_LABEL = text_op("echo '$label' >>", "echo $label >>")
PRINTF_LABEL = text_op("echo '$label' >>", "printf '%s' $label >>")
# Each op of a unit applies to the tree the unit is given, so these take QUOTE_LABEL's change out by altering it,
# put it back by adding its new text elsewhere, and take it out again by adding a second copy of that text.
ALTER_LABEL = text_op("'$label' >>", "'$label' >|")
RESTORE_LABEL = text_op("cat '$input1' > '$output1' &&", "cat '$input1' > '$output1' &&\necho '$label' >> /dev/null &&")
COPY_LABEL = text_op("cat '$input1'", "echo '$label' >> x; cat '$input1'")
NEW_HELP = text_op("Old help.", "New help.", path="help")
NEW_HELP_2 = text_op("help.", "help!", path="help")
CAT_DASHES_FIRST = text_op("cat '$input1' >", "cat -- '$input1' >")


def undoes_after_quote_label(tmp_path: Path, ops: List[Dict[str, Any]]) -> UnitResult:
    """A unit of ``ops`` on the probe once a unit of QUOTE_LABEL applied, with every rule."""
    probe = write_tool(tmp_path / "probe.xml")
    first = (PatchOp.model_validate(QUOTE_LABEL).body,)
    applied = evaluate_unit(probe.xml_tree, first)
    assert applied.tree is not None
    bodies = [PatchOp.model_validate(op).body for op in ops]
    return evaluate_unit(applied.tree, bodies, [EarlierUnit("security", first)], every_rule=True)


@pytest.mark.parametrize(
    "ops,undoing",
    [
        pytest.param([UNQUOTE_LABEL], [0], id="one_op"),
        pytest.param([PRINTF_LABEL], [0], id="one_op_neither"),
        pytest.param([CAT_DASHES_FIRST, UNQUOTE_LABEL, NEW_HELP], [1], id="between_harmless_ops"),
        pytest.param([UNQUOTE_LABEL, NEW_HELP], [0], id="then_a_harmless_op"),
        # taken out, put back, taken out again: the last op that undid it
        pytest.param([ALTER_LABEL, RESTORE_LABEL, COPY_LABEL], [2], id="break_restore_break"),
        pytest.param(
            [ALTER_LABEL, RESTORE_LABEL, NEW_HELP, COPY_LABEL, NEW_HELP_2], [3], id="break_restore_break_harmless"
        ),
        # taken out and put back: the earlier op reads as applied once the unit applied, so it isn't undone
        pytest.param([ALTER_LABEL, RESTORE_LABEL], [], id="break_restore"),
    ],
)
def test_an_undo_names_the_op_that_undid_the_earlier_op(
    tmp_path: Path, ops: List[Dict[str, Any]], undoing: List[int]
) -> None:
    result = undoes_after_quote_label(tmp_path, ops)
    undone = [m for m in result.mismatches if m.reason is MismatchReason.UNDOES_EARLIER_UNIT]
    assert [m.op_index for m in undone] == undoing
    assert all((m.earlier_unit, m.earlier_op_index) == ("security", 0) for m in undone)
    # the detail doesn't name the op that undid it, so load logs and states don't change
    if undone and result.mismatch is undone[0]:
        assert result.detail == f"undoes the earlier security unit's op 0: {undone[0].classification}"


def test_a_unit_that_undoes_and_restores_an_earlier_op_breaks_its_own_rules_only(tmp_path: Path) -> None:
    result = undoes_after_quote_label(tmp_path, [ALTER_LABEL, RESTORE_LABEL])
    # the first op no longer reads as applied once the second one put the earlier change back
    assert result.mismatches == (UnitMismatch(MismatchReason.NOT_IDEMPOTENT, op_index=0),)


def test_an_undo_without_every_rule_names_the_op_that_undid_it(tmp_path: Path) -> None:
    probe = write_tool(tmp_path / "probe.xml")
    first = (PatchOp.model_validate(QUOTE_LABEL).body,)
    applied = evaluate_unit(probe.xml_tree, first)
    assert applied.tree is not None
    bodies = [PatchOp.model_validate(op).body for op in (CAT_DASHES_FIRST, PRINTF_LABEL)]
    result = evaluate_unit(applied.tree, bodies, [EarlierUnit("security", first)])
    assert result.mismatches == (result.mismatch,)
    assert result.mismatch is not None and result.mismatch.op_index == 1


TWO_UNDONE_BY_TWO = [replace_label_param(DIGITS, LETTERS), PRINTF_LABEL]


def test_two_earlier_ops_undone_by_different_ops(tmp_path: Path) -> None:
    """Each earlier op undone is its own mismatch, in the earlier unit's op order, with the op that undid it; the
    unit's first mismatch is about the first earlier op undone, whichever op undid it."""
    doc = security_and_compat_doc([QUOTE_LABEL, SANITIZER_DIGITS], TWO_UNDONE_BY_TWO)
    evaluation = probe_evaluation(tmp_path, doc)
    compat = evaluation.units[1].result
    assert compat is not None and compat.state == "mismatch"
    undone = [
        (m.earlier_op_index, m.op_index) for m in compat.mismatches if m.reason is MismatchReason.UNDOES_EARLIER_UNIT
    ]
    assert undone == [(0, 1), (1, 0)]
    assert compat.mismatch is not None
    assert (compat.mismatch.earlier_op_index, compat.mismatch.op_index) == (0, 1)
    assert compat.detail == "undoes the earlier security unit's op 0: neither"


@pytest.mark.parametrize(
    "compat",
    [
        pytest.param(UNDOES_THE_SECURITY_UNIT["classification"][0], id="classification"),
        pytest.param(TWO_UNDONE_BY_TWO, id="two_undone"),
        pytest.param([CAT_DASHES_FIRST, PRINTF_LABEL], id="after_a_harmless_op"),
    ],
)
def test_an_undo_op_index_names_an_op_of_its_own_unit(tmp_path: Path, compat: List[Dict[str, Any]]) -> None:
    security_ops = [QUOTE_LABEL, SANITIZER_DIGITS]
    doc = interleaved_doc(security_ops, compat)
    evaluation = probe_evaluation(tmp_path, doc)
    security, unit = evaluation.units
    assert unit.kind == "compat" and unit.ops == (0, 2)
    assert unit.result is not None and unit.result.mismatches
    for found in unit.result.mismatches:
        assert found.reason is MismatchReason.UNDOES_EARLIER_UNIT
        assert found.op_index is not None and found.earlier_op_index is not None
        assert doc["ops"][unit.ops[found.op_index]] == {**compat[found.op_index], "kind": "compat"}
        assert doc["ops"][security.ops[found.earlier_op_index]] == {
            **security_ops[found.earlier_op_index],
            "kind": "security",
        }
        bodies = [PatchOp.model_validate(op).body for op in compat]
        undone = PatchOp.model_validate(security_ops[found.earlier_op_index]).body
        assert found.op_index == undoing_op(unit.input_tree, bodies, undone)


# Files with a unit that undoes an earlier unit's op, on the tool each is for, and the states of their units: the
# earlier unit applied or already applied in the tool, one or two earlier ops undone, by the last of several ops that
# take it out, two earlier units. (test_an_undo_op_index_names_an_op_of_its_own_unit covers interleaved files.)
APPLIED_THEN_UNDONE = ["applied", "mismatch"]
UNDO_FILES = {
    **{
        f"undoes_{name}": (
            security_and_compat_doc([QUOTE_LABEL, SANITIZER_DIGITS], compat),
            PROBE_TOOL,
            APPLIED_THEN_UNDONE,
        )
        for name, (compat, _, _) in UNDOES_THE_SECURITY_UNIT.items()
    },
    "two_undone": (
        security_and_compat_doc([QUOTE_LABEL, SANITIZER_DIGITS], TWO_UNDONE_BY_TWO),
        PROBE_TOOL,
        APPLIED_THEN_UNDONE,
    ),
    "break_restore_break": (
        security_and_compat_doc([QUOTE_LABEL], [ALTER_LABEL, RESTORE_LABEL, COPY_LABEL]),
        PROBE_TOOL,
        APPLIED_THEN_UNDONE,
    ),
    "already_applied": (
        security_and_compat_doc([QUOTE_LABEL], [UNQUOTE_LABEL]),
        PROBE_TOOL.replace("echo $label >>", "echo '$label' >>"),
        ["already_applied", "mismatch"],
    ),
    "two_earlier_units": (
        mixed_python2to3_doc(
            {**NE_OP, "kind": "python2to3"},
            {**QUOTE_LABEL, "kind": "security"},
            {**text_op("#if $a != 1", "#if $a != 2"), "kind": "compat"},
            {**UNQUOTE_LABEL, "kind": "compat"},
            needed_from="26.1",
            galaxy_change=GALAXY_CHANGE,
        ),
        PY2_TOOL,
        ["applied", "applied", "mismatch"],
    ),
}


@pytest.mark.parametrize("every_rule", [True, False], ids=["every_rule", "first_rule"])
@pytest.mark.parametrize("doc,tool,states", UNDO_FILES.values(), ids=UNDO_FILES.keys())
def test_a_file_level_undo_always_names_the_op_that_undid_it(
    tmp_path: Path, doc: Dict[str, Any], tool: str, states: List[str], every_rule: bool
) -> None:
    """Through evaluate_patch_file and evaluate_ops, an earlier unit is one taken into the tool or already applied, so
    each of its ops reads as applied on the tree a later unit starts from: the op that undid it is always found."""
    evaluation = probe_evaluation(tmp_path, doc, tool, every_rule=every_rule)
    tree = xml_source(with_guard_script(tmp_path / "tools" / "probe.xml")).xml_tree
    ops = [PatchOp.model_validate(op) for op in doc["ops"]]
    by_ops = evaluate_ops(ops, tree, kind=doc["kind"], needed_from=doc.get("needed_from"), every_rule=every_rule)
    for units in (evaluation.units, by_ops.units):
        assert [unit.result.state if unit.result else None for unit in units] == states
        undone = [
            (unit, found)
            for unit in units
            if unit.result is not None
            for found in unit.result.mismatches
            if found.reason is MismatchReason.UNDOES_EARLIER_UNIT
        ]
        # without every_rule, a unit lists the first rule it breaks only, which may be another one
        assert undone or not every_rule
        for unit, found in undone:
            assert found.op_index is not None and 0 <= found.op_index < len(unit.ops)
            assert doc["ops"][unit.ops[found.op_index]]["kind"] == unit.kind
            (earlier,) = [u for u in units if u.kind == found.earlier_unit]
            assert found.earlier_op_index is not None and 0 <= found.earlier_op_index < len(earlier.ops)


@pytest.mark.parametrize(
    "ops,op_index",
    [
        # the earlier op never reads as applied: no op undid it
        pytest.param([NEW_HELP], None, id="never_held"),
        # the unit's first op makes it read as applied (and isn't idempotent), the second takes it out again
        pytest.param([QUOTE_LABEL, COPY_LABEL], 1, id="held_then_undone"),
    ],
)
def test_evaluate_unit_given_an_earlier_unit_the_tree_does_not_hold(
    tmp_path: Path, ops: List[Dict[str, Any]], op_index: Optional[int]
) -> None:
    """evaluate_unit called directly with an earlier op the tree doesn't hold (no unit loop gives it that): op_index is
    None only when that op reads as applied neither on the tree nor after any of the unit's ops."""
    probe = write_tool(tmp_path / "probe.xml")
    earlier = [EarlierUnit("security", (PatchOp.model_validate(QUOTE_LABEL).body,))]
    bodies = [PatchOp.model_validate(op).body for op in ops]
    result = evaluate_unit(probe.xml_tree, bodies, earlier, every_rule=True)
    (found,) = [m for m in result.mismatches if m.reason is MismatchReason.UNDOES_EARLIER_UNIT]
    assert (found.earlier_unit, found.earlier_op_index, found.op_index) == ("security", 0, op_index)
    assert found.op_index == undoing_op(probe.xml_tree, bodies, earlier[0].bodies[0])


# --- script guards ---

GUARD = ScriptGuard.model_validate(SCRIPT_GUARD)
SCRIPT = "print('installed')\n"
SCRIPT_NAME = "the installed script scripts/probe.py"
FIXED = "print('fixed')\n"
FIXED_SHA256 = sha256_text(FIXED)


def tool_dir_with(tmp_path: Path, script: Optional[str] = SCRIPT) -> Path:
    tool_dir = tmp_path / "tools"
    (tool_dir / "scripts").mkdir(parents=True)
    if script is not None:
        (tool_dir / "scripts" / "probe.py").write_text(script)
    return tool_dir


def test_script_guard_match(tmp_path: Path) -> None:
    assert GUARD.sha256 == sha256_text(SCRIPT)
    result = check_script_guard(GUARD, str(tool_dir_with(tmp_path)))
    assert result == ScriptGuardResult(None, ScriptGuardOutcome.MATCH)


def test_script_guard_unknown_without_a_tool_directory() -> None:
    assert check_script_guard(GUARD, None) == ScriptGuardResult(
        f"no tool directory is known, so {SCRIPT_NAME} can't be checked against script_sha256",
        ScriptGuardOutcome.UNKNOWN,
    )


def make_differing(tool_dir: Path, outside: Path) -> None:
    (tool_dir / "scripts" / "probe.py").write_text(FIXED)


def make_missing(tool_dir: Path, outside: Path) -> None:
    pass


def make_directory(tool_dir: Path, outside: Path) -> None:
    (tool_dir / "scripts" / "probe.py").mkdir()


def make_fifo(tool_dir: Path, outside: Path) -> None:
    os.mkfifo(tool_dir / "scripts" / "probe.py")


def make_outside(tool_dir: Path, outside: Path) -> None:
    (outside / "probe.py").write_text(SCRIPT)
    (tool_dir / "scripts" / "probe.py").symlink_to(outside / "probe.py")


def make_unreadable(tool_dir: Path, outside: Path) -> None:
    script = tool_dir / "scripts" / "probe.py"
    script.write_text(SCRIPT)
    script.chmod(0)


GUARD_MISMATCHES = {
    "differs": (make_differing, f"{SCRIPT_NAME} differs from the one in script_sha256 (sha256 {FIXED_SHA256})"),
    "missing": (make_missing, f"{SCRIPT_NAME} is missing"),
    "directory": (make_directory, f"{SCRIPT_NAME} is not a regular file"),
    "fifo": (make_fifo, f"{SCRIPT_NAME} is not a regular file"),
    "outside": (make_outside, f"{SCRIPT_NAME} resolves outside the tool directory"),
    "unreadable": (make_unreadable, f"can't read {SCRIPT_NAME}: Permission denied"),
}


@pytest.mark.parametrize("make,failure", GUARD_MISMATCHES.values(), ids=GUARD_MISMATCHES.keys())
def test_script_guard_mismatch(tmp_path: Path, make: Any, failure: str) -> None:
    tool_dir = tool_dir_with(tmp_path, script=None)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    make(tool_dir, outside)
    if make is make_unreadable and os.access(tool_dir / "scripts" / "probe.py", os.R_OK):
        pytest.skip("this user reads files without read permission")
    assert check_script_guard(GUARD, str(tool_dir)) == ScriptGuardResult(failure, ScriptGuardOutcome.MISMATCH)


def test_script_guard_outcomes_are_strings() -> None:
    assert [outcome.value for outcome in ScriptGuardOutcome] == ["match", "mismatch", "unknown"]
    assert isinstance(ScriptGuardOutcome.UNKNOWN, str)


@pytest.mark.parametrize("enum", [ParameterModelComparison, MismatchReason, ScriptGuardOutcome, NotAKeyReason])
def test_result_enums_print_their_values(enum: Type[Enum]) -> None:
    for member in enum:
        logged = logging.makeLogRecord({"msg": "%s", "args": (member,)}).getMessage()
        assert str(member) == f"{member}" == logged == member.value
        assert f"{member:>30}" == f"{member.value:>30}"


def test_an_unknown_script_guard_still_mismatches_at_load(tmp_path: Path) -> None:
    tool_dir = tool_dir_with(tmp_path)
    write_tool(tool_dir / "probe.xml")
    doc = security_doc(QUOTE_LABEL, script_sha256=SCRIPT_GUARD)
    db = load_db(write_collection(tmp_path / "c", {LOCAL_PROBE: doc}))
    # the same tool, read from its tree: no file, so no tool directory
    from_tree = get_tool_source(xml_tree=write_tool(tool_dir / "probe.xml").xml_tree)
    assert db.apply_patches(from_tree) is from_tree
    (state,) = patch_states(from_tree)
    assert (state.state, state.detail) == ("mismatch", check_script_guard(GUARD, None).failure)
    applied = db.apply_patches(write_tool(tool_dir / "probe.xml"))
    assert [s.state for s in patch_states(applied)] == ["applied"]


# --- one patch file without a database ---

EVALUATION_CONFIGS = {
    "default": {},
    "identical_cap": {"reproducibility": "identical"},
    "no_dependency_changes": {"reproducibility": "rejects_inputs", "dependency_changes": False},
    "series_26_0": {"galaxy_series": "26.0"},
    "series_26_1": {"galaxy_series": "26.1", "dependency_changes": False},
}


def with_guard_script(tool_path: Path) -> Path:
    (tool_path.parent / "scripts").mkdir(parents=True, exist_ok=True)
    (tool_path.parent / "scripts" / "probe.py").write_text(PROBE_SCRIPT)
    return tool_path


def xml_source(tool_path: Path) -> XmlToolSource:
    tool = get_tool_source(str(tool_path))
    assert isinstance(tool, XmlToolSource)
    return tool


def evaluate_like_the_database(
    root: Path, tool_path: Path, config: Dict[str, Any], tool_dir: bool = True
) -> Tuple[FileEvaluation, Any, Any]:
    """The file's evaluation, and the tool before and after ToolPatchDatabase.apply_patches with the same collection."""
    tool = get_tool_source(str(tool_path))
    if not tool_dir:
        tool = get_tool_source(xml_tree=xml_source(tool_path).xml_tree)
    db = load_db(root, **config)
    patched = db.apply_patches(tool)
    collection = PatchCollection(str(root))
    key = patch_key(tool, None)
    assert key is not None
    rel = collection.version_file(key)
    assert rel is not None
    loaded = collection.load(rel)
    assert loaded is not None
    tree = xml_source(tool_path).xml_tree
    before = etree.tostring(tree)
    evaluation = evaluate_patch_file(
        loaded.patch,
        tree,
        key=key,
        collection=CollectionRef(name=collection.name, version=collection.version),
        path=rel,
        sha256=loaded.sha256,
        policy=db.policy,
        galaxy_series=db.galaxy_series,
        tool_dir=str(tool_path.parent) if tool_dir else None,
        code=collection.code,
    )
    assert etree.tostring(tree) == before
    return evaluation, tool, patched


def assert_same_as_the_database(evaluation: FileEvaluation, tool: Any, patched: Any) -> None:
    assert patched.patch_state is not None
    assert isinstance(evaluation.states, tuple) and isinstance(evaluation.units, tuple)
    assert list(evaluation.states) == patched.patch_state.states
    if evaluation.tree is None:
        assert patched is tool
    else:
        assert patched is not tool
        assert etree.tostring(evaluation.tree) == etree.tostring(patched.xml_tree)


@pytest.mark.parametrize("config", EVALUATION_CONFIGS.values(), ids=EVALUATION_CONFIGS.keys())
@pytest.mark.parametrize("variant", ["installed", "other_content", "no_tool_directory"])
@pytest.mark.parametrize("collection", sorted(GUARD_FIXTURES.iterdir()), ids=lambda p: p.name)
def test_evaluate_patch_file_on_galaxys_fixtures(
    tmp_path: Path, collection: Path, variant: str, config: Dict[str, Any]
) -> None:
    (key,) = PatchCollection(str(collection)).keys()
    tool_path = Path(functional_test_tool_path(f"{key[1]}.xml"))
    if variant == "other_content":
        copy = tmp_path / tool_path.name
        copy.write_text(tool_path.read_text() + "<!-- installed from another revision -->\n")
        tool_path = copy
    evaluation, tool, patched = evaluate_like_the_database(
        collection, tool_path, config, tool_dir=variant != "no_tool_directory"
    )
    assert_same_as_the_database(evaluation, tool, patched)


RETYPE_A_DOC = security_doc(RETYPE_A)
EVALUATED_FILES = {
    **{f"valid_{param.id}": (param.values[0], PROBE_TOOL) for param in VALID_PATCH_FILES},
    **{f"mismatch_{name}": (security_doc(*ops), PROBE_TOOL) for name, (ops, _, _) in MISMATCHES.items()},
    **{f"removal_{name}": (security_doc(op), tool) for name, (tool, op, *_) in REMOVALS.items()},
    "already_applied": (security_doc(QUOTE_LABEL, checks=CHECKS), PROBE_TOOL.replace("echo $label", "echo '$label'")),
    "failing_checks": (security_doc(QUOTE_LABEL, checks=CHECKS), PROBE_TOOL),
    "passing_checks": (security_doc(QUOTE_LABEL, checks=PASSING_CHECKS), PROBE_TOOL),
    "checks_fixed_otherwise": (security_doc(QUOTE_LABEL, checks=CHECKS), OTHERWISE_FIXED_TOOL),
    "checks_twice": (security_doc(QUOTE_LABEL, checks=CHECKS, advisory=PARTIAL_FIX_ADVISORY), TWICE_TOOL),
    "checks_and_cap": (security_doc(QUOTE_LABEL, checks=CHECKS, reproducibility="ordinary_inputs"), PROBE_TOOL),
    "guard": (security_doc(QUOTE_LABEL, script_sha256=SCRIPT_GUARD), PROBE_TOOL),
    "guard_checks_advisory": (
        security_doc(QUOTE_LABEL, script_sha256=SCRIPT_GUARD, checks=CHECKS, advisory=PARTIAL_FIX_ADVISORY),
        PROBE_TOOL,
    ),
    "guard_differs": (
        security_doc(QUOTE_LABEL, script_sha256={**SCRIPT_GUARD, "sha256": FIXED_SHA256}),
        PROBE_TOOL,
    ),
    "dependencies": (security_doc(REQUIREMENT_OP, changes_dependencies=True), REQUIREMENT_TOOL),
    "mixed": (MIXED_SECURITY_APPLIED_COMPAT_MISMATCH, PROBE_TOOL),
    "compat": (compat_doc(text_op("cat '$input1' >", "cat -- '$input1' >")), PROBE_TOOL),
    "python2to3": (python2to3_doc(NE_OP), PY2_TOOL),
    "python2to3_guard": (python2to3_doc(NE_OP, script_sha256=SCRIPT_GUARD), PY2_TOOL),
    "advisory_only": (security_doc(**ADVISORY_ONLY, advisory=PARTIAL_FIX_ADVISORY), PROBE_TOOL),
    "advisory_unknown_code": (security_doc(QUOTE_LABEL, advisory={**ADVISORY, "code": "not_in_codes"}), PROBE_TOOL),
    **{
        f"undoes_{name}": (security_and_compat_doc([QUOTE_LABEL, SANITIZER_DIGITS], compat), PROBE_TOOL)
        for name, (compat, _, _) in UNDOES_THE_SECURITY_UNIT.items()
    },
    **{
        f"{param.id}_{name}": (security_doc(QUOTE_LABEL, checks=[*readable, param.values[0]]), PROBE_TOOL)
        for param in FUTURE_CHECKS
        for name, readable in (
            ("alone", []),
            ("beside_passing_checks", PASSING_CHECKS),
            ("beside_failing_checks", CHECKS),
        )
    },
}


@pytest.mark.parametrize("config", EVALUATION_CONFIGS.values(), ids=EVALUATION_CONFIGS.keys())
@pytest.mark.parametrize("doc,tool", EVALUATED_FILES.values(), ids=EVALUATED_FILES.keys())
def test_evaluate_patch_file_gives_the_database_states(
    tmp_path: Path, doc: Dict[str, Any], tool: str, config: Dict[str, Any]
) -> None:
    tool_path = with_guard_script(tmp_path / "tools" / "probe.xml")
    tool_path.write_text(tool)
    key = patch_key(get_tool_source(str(tool_path)), None)
    assert key is not None
    root = write_collection(tmp_path / "c", {"/".join(key) + ".yml": doc}, codes=CODES)
    evaluation, tool_source, patched = evaluate_like_the_database(root, tool_path, config)
    assert_same_as_the_database(evaluation, tool_source, patched)


def probe_evaluation(tmp_path: Path, doc: Dict[str, Any], tool: str = PROBE_TOOL, **kwds: Any) -> FileEvaluation:
    tool_path = with_guard_script(tmp_path / "tools" / "probe.xml")
    tool_path.write_text(tool)
    patch = PatchFile.model_validate(doc)
    kwds.setdefault("tool_dir", str(tool_path.parent))
    return evaluate_patch_file(
        patch,
        xml_source(tool_path).xml_tree,
        key=("_local", "patch_probe", "1.0+galaxy0"),
        collection=CollectionRef(name="mine", version="1"),
        path="patches/_local/patch_probe/1.0+galaxy0.yml",
        sha256="0" * 64,
        **kwds,
    )


def test_evaluate_patch_file_names_the_file_in_its_states(tmp_path: Path) -> None:
    evaluation = probe_evaluation(tmp_path, security_doc(QUOTE_LABEL))
    (state,) = evaluation.states
    assert (state.state, state.key, state.collection, state.path, state.digest) == (
        "applied",
        "_local/patch_probe/1.0+galaxy0",
        CollectionRef(name="mine", version="1"),
        "patches/_local/patch_probe/1.0+galaxy0.yml",
        "0" * 64,
    )
    assert evaluation.tree is not None
    assert "echo '$label' >>" in str(evaluation.tree.getroot().findtext("command"))
    assert evaluation.script_guard is None
    (unit,) = evaluation.units
    assert (unit.kind, unit.ops) == ("security", (0,))
    assert unit.result is not None and unit.result.state == "applied"


def test_evaluate_patch_file_units_index_the_files_ops(tmp_path: Path) -> None:
    doc = security_doc(
        {**text_op("cat '$input1' >", "cat -- '$input1' >"), "kind": "compat"},
        {**NO_ANCHOR, "kind": "security"},
        {**QUOTE_LABEL, "kind": "security"},
        {**text_op("absent anchor", "x"), "kind": "compat", "needed_from": "26.2"},
        kind="mixed",
        needed_from="26.1",
        galaxy_change=GALAXY_CHANGE,
        upstream=[{**UPSTREAM, "kind": "security"}],
    )
    evaluation = probe_evaluation(tmp_path, doc, galaxy_series="26.1")
    assert [(u.kind, u.ops) for u in evaluation.units] == [("security", (1, 2)), ("compat", (0,))]
    security, compat = (u.result for u in evaluation.units)
    assert security is not None and security.mismatch == UnitMismatch(
        MismatchReason.OP_DOES_NOT_APPLY, op_index=0, classifications=("neither", "pre")
    )
    # op_index 0 of the security unit is the file's op 1
    assert evaluation.units[0].ops[security.mismatch.op_index or 0] == 1
    assert compat is not None and compat.state == "applied"
    # every compat op gated out: the unit is skipped, with no ops and no result
    gated = probe_evaluation(tmp_path / "gated", doc, galaxy_series="26.0")
    assert gated.units[1] == UnitEvaluation("compat", (), None, gated.units[0].input_tree)
    assert [s.state for s in gated.states if s.kind == "compat"] == ["skipped"]


@pytest.mark.parametrize("tool_dir", ["installed", "differs", "none"])
def test_evaluate_patch_file_reports_the_script_guard(tmp_path: Path, tool_dir: str) -> None:
    doc = security_doc(QUOTE_LABEL, script_sha256=SCRIPT_GUARD)
    kwds: Dict[str, Any] = {"tool_dir": None} if tool_dir == "none" else {}
    if tool_dir == "differs":
        doc = security_doc(QUOTE_LABEL, script_sha256={**SCRIPT_GUARD, "sha256": FIXED_SHA256})
    evaluation = probe_evaluation(tmp_path, doc, **kwds)
    guard = evaluation.script_guard
    assert guard is not None
    outcome = {"installed": "match", "differs": "mismatch", "none": "unknown"}[tool_dir]
    assert guard.outcome is ScriptGuardOutcome(outcome)
    (unit,) = evaluation.units
    assert unit.result is not None
    if outcome == "match":
        assert unit.result.state == "applied" and unit.result.mismatch is None
    else:
        assert unit.result.state == "mismatch"
        assert unit.result.mismatch == UnitMismatch(MismatchReason.SCRIPT_GUARD)
        assert unit.result.mismatches == (unit.result.mismatch,)
        assert unit.result.detail == guard.failure == evaluation.states[0].detail
        assert evaluation.tree is None


def test_evaluate_patch_file_runs_the_checks_on_the_tool_as_it_loads(tmp_path: Path) -> None:
    doc = security_doc(QUOTE_LABEL, checks=CHECKS)
    evaluation = probe_evaluation(tmp_path, doc)
    assert [(s.state, s.checks, s.failed_checks) for s in evaluation.states] == [
        ("applied", "failed", [PRESENT_REASON]),
        ("exposed", "failed", [PRESENT_REASON]),
    ]
    # the absent check reads the patched command, where the label is quoted
    assert ABSENT_REASON not in evaluation.states[0].failed_checks
    unchecked = probe_evaluation(tmp_path / "unchecked", doc, run_checks=False)
    assert [(s.state, s.checks, s.failed_checks) for s in unchecked.states] == [("applied", None, [])]
    assert unchecked.tree is not None and evaluation.tree is not None
    assert etree.tostring(unchecked.tree) == etree.tostring(evaluation.tree)


PROBE_FILE_LABEL = "mine 1 patches/_local/patch_probe/1.0+galaxy0.yml"
# (readable checks beside the check Galaxy can't read, the security states' checks outcome, the failing checks'
# reasons)
BESIDE_A_CHECK_GALAXY_CANT_READ = {
    "alone": ([], "unreadable", []),
    "beside_passing": (PASSING_CHECKS, "unreadable", []),
    "beside_failing": (CHECKS, "failed", [PRESENT_REASON]),
}


def unreadable_warnings(caplog: pytest.LogCaptureFixture) -> List[str]:
    return [r.getMessage() for r in caplog.records if "checks Galaxy can't read" in r.getMessage()]


@pytest.mark.parametrize(
    "readable,checks,failed",
    BESIDE_A_CHECK_GALAXY_CANT_READ.values(),
    ids=BESIDE_A_CHECK_GALAXY_CANT_READ.keys(),
)
@pytest.mark.parametrize("check,key", FUTURE_CHECKS)
def test_evaluate_patch_file_reports_checks_galaxy_cant_read(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    check: Dict[str, Any],
    key: str,
    readable: List[Dict[str, Any]],
    checks: str,
    failed: List[str],
) -> None:
    monkeypatch.setattr(patch_checks, "_unreadable", set())
    doc = security_doc(QUOTE_LABEL, checks=[*readable, check])
    labels = [future_label(check)]
    with caplog.at_level(logging.WARNING, logger="galaxy.tool_util.patches"):
        evaluations = [probe_evaluation(tmp_path / str(i), doc) for i in range(2)]
    expected = [("applied", checks, failed, labels), *([("exposed", checks, failed, labels)] if failed else [])]
    # the ops apply as they do without the entry
    without = probe_evaluation(tmp_path / "without", security_doc(QUOTE_LABEL, checks=readable or None))
    for evaluation in evaluations:
        assert [(s.state, s.checks, s.failed_checks, s.unreadable_checks) for s in evaluation.states] == expected
        assert evaluation.tree is not None and without.tree is not None
        assert etree.tostring(evaluation.tree) == etree.tostring(without.tree)
    # one warning for the file, however often it is evaluated, as at load
    assert unreadable_warnings(caplog) == [
        f'tool patches: {PROBE_FILE_LABEL} has checks Galaxy can\'t read, not run: "{future_label(check)}"'
    ]
    # without running checks, none is reported or warned about
    monkeypatch.setattr(patch_checks, "_unreadable", set())
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="galaxy.tool_util.patches"):
        unchecked = probe_evaluation(tmp_path / "unchecked", doc, run_checks=False)
    assert [(s.state, s.checks, s.unreadable_checks) for s in unchecked.states] == [("applied", None, [])]
    assert unreadable_warnings(caplog) == []


def test_evaluate_patch_file_and_the_database_warn_once_between_them(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(patch_checks, "_unreadable", set())
    tool_path = with_guard_script(tmp_path / "tools" / "probe.xml")
    tool_path.write_text(PROBE_TOOL)
    root = write_collection(tmp_path / "c", {LOCAL_PROBE: security_doc(QUOTE_LABEL, checks=[FUTURE_TYPE_CHECK])})
    with caplog.at_level(logging.WARNING, logger="galaxy.tool_util.patches"):
        evaluation, tool_source, patched = evaluate_like_the_database(root, tool_path, {})
    assert_same_as_the_database(evaluation, tool_source, patched)
    assert [(s.checks, s.unreadable_checks) for s in evaluation.states] == [
        ("unreadable", [future_label(FUTURE_TYPE_CHECK)])
    ]
    assert len(unreadable_warnings(caplog)) == 1


def test_the_checks_outcome_type_is_exported() -> None:
    import galaxy.tool_util.patches as patches
    from galaxy.tool_util.patches import model

    assert "ChecksOutcome" in patches.__all__
    assert ChecksOutcome is model.ChecksOutcome
    assert get_args(ChecksOutcome) == ("passed", "failed", "unreadable")


def test_the_states_of_a_file_that_fails_to_load_serve_its_checks_galaxy_cant_read(tmp_path: Path) -> None:
    # its ops don't run; its readable checks do, and a failing one makes it exposed, listing both
    doc = security_doc({**QUOTE_LABEL, "note": "x"}, checks=[*CHECKS, FUTURE_TYPE_CHECK])
    db = load_db(write_collection(tmp_path / "c", {LOCAL_PROBE: doc}))
    patched = db.apply_patches(write_tool(tmp_path / "tools" / "probe.xml"))
    served = patches_as_dicts(patched.patch_state) or []
    assert [(d["state"], d["detail"], d["checks"], d["failed_checks"], d["unreadable_checks"]) for d in served] == [
        (
            "exposed",
            "the file doesn't load, only its checks ran",
            "failed",
            [ABSENT_REASON, PRESENT_REASON],
            [future_label(FUTURE_TYPE_CHECK)],
        )
    ]


def test_evaluate_patch_file_reads_advisory_codes_through_its_lookup(tmp_path: Path) -> None:
    doc = security_doc(**ADVISORY_ONLY, advisory=PARTIAL_FIX_ADVISORY)
    (without,) = probe_evaluation(tmp_path, doc).states
    assert without.advisory is not None
    assert (without.advisory.level, without.advisory.message) == (None, None)
    codes = PatchCollection(str(write_collection(tmp_path / "c", {}, codes=CODES)))
    (with_codes,) = probe_evaluation(tmp_path / "with", doc, code=codes.code).states
    assert with_codes.advisory is not None
    assert (with_codes.advisory.level, with_codes.advisory.message) == ("must_fix", "Upgrade to 1.0+galaxy1 or later.")


def test_evaluate_patch_file_applies_the_policy(tmp_path: Path) -> None:
    doc = security_doc(QUOTE_LABEL, reproducibility="ordinary_inputs")
    capped = probe_evaluation(tmp_path, doc, policy=PatchPolicy(reproducibility="identical"))
    assert [(s.state, s.advisory.code if s.advisory else None) for s in capped.states] == [
        ("advisory", "reproducibility_above_cap")
    ]
    assert capped.tree is None
    # the unit itself applied; the policy kept it from the tool
    (unit,) = capped.units
    assert unit.result is not None and unit.result.state == "applied"
    assert [s.state for s in probe_evaluation(tmp_path / "default", doc).states] == ["applied"]


def test_evaluate_patch_file_refuses_a_series_that_isnt_one(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="galaxy_series must be a release series"):
        probe_evaluation(tmp_path, security_doc(QUOTE_LABEL), galaxy_series="26")


def test_the_database_evaluates_its_files_with_evaluate_patch_files_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []
    original = patch_database._evaluate_file

    def counting(*args: Any, **kwargs: Any) -> FileEvaluation:
        calls.append(kwargs["rel"])
        return original(*args, **kwargs)

    monkeypatch.setattr(patch_database, "_evaluate_file", counting)
    root = write_collection(tmp_path / "c", {LOCAL_PROBE: security_doc(QUOTE_LABEL)})
    db: ToolPatchDatabase = load_db(root)
    db.apply_patches(write_tool(tmp_path / "tools" / "probe.xml"))
    probe_evaluation(tmp_path / "direct", security_doc(QUOTE_LABEL))
    assert calls == [f"patches/{LOCAL_PROBE}", "patches/_local/patch_probe/1.0+galaxy0.yml"]


# --- result types hold tuples ---


def test_results_hold_tuples_and_hash_where_their_members_do(tmp_path: Path) -> None:
    assert isinstance(selector_problems("9x/9y"), tuple)
    invalid = validate_patch_bytes(content_bytes(security_doc(text_op("a", "a"))), override=False)
    assert isinstance(invalid.problems, tuple)
    assert (invalid.ignored, invalid.dropped) == ((), ())
    assert hash(invalid.problems)
    valid = validate_patch_data(security_doc(QUOTE_LABEL, note="x"))
    assert (valid.problems, valid.ignored) == ((), ("note",))
    within = evaluate("present", within=".//param[validator]", path="validator")
    assert isinstance(within.hits, tuple) and isinstance(within.unmatched_within, tuple)
    assert hash(within) == hash(evaluate("present", within=".//param[validator]", path="validator"))
    assert {within, within} == {within}
    collection = PatchCollection(str(walk_fixture(tmp_path / "walk")))
    assert isinstance(collection.skipped, tuple) and hash(collection.skipped)
    doc = security_doc(
        {**text_op("cat '$input1' >", "cat -- '$input1' >"), "kind": "compat"},
        {**NO_ANCHOR, "kind": "security"},
        kind="mixed",
        needed_from="26.2",
        galaxy_change=GALAXY_CHANGE,
        upstream=[{**UPSTREAM, "kind": "security"}],
    )
    evaluation = probe_evaluation(tmp_path / "file", doc, galaxy_series="26.1")
    assert isinstance(evaluation.states, tuple) and isinstance(evaluation.units, tuple)
    security, compat = evaluation.units
    assert isinstance(security.ops, tuple) and security.result is not None
    assert security.result.mismatch is not None and hash(security.result.mismatch)
    # a unit's result is frozen and hashes, so the unit does too, with or without a result
    assert hash(security.result) and hash(security)
    with pytest.raises(FrozenInstanceError):
        security.result.state = "applied"  # type: ignore[misc]
    assert compat == UnitEvaluation("compat", (), None, security.input_tree) and hash(compat)
    applied = probe_evaluation(tmp_path / "applied", security_doc(QUOTE_LABEL)).units[0]
    assert (
        applied.result is not None
        and applied.result.state == "applied"
        and isinstance(applied.result.tree, etree._ElementTree)
    )
    assert hash(applied) == hash(applied) and {applied, applied} == {applied}


# --- each unit's input tree ---


def test_each_unit_has_the_tree_it_is_evaluated_on(tmp_path: Path) -> None:
    tool_path = tmp_path / "py2.xml"
    tool_path.write_text(PY2_TOOL)
    tree = xml_source(tool_path).xml_tree
    before = etree.tostring(tree)
    doc = mixed_python2to3_doc(
        {**QUOTE_LABEL, "kind": "security"},
        {**NE_OP, "kind": "python2to3"},
        {**text_op("absent anchor", "x"), "kind": "compat", "needed_from": "26.2"},
        {**text_op("cat '$input1' >", "cat -- '$input1' >"), "kind": "compat"},
        needed_from="26.1",
        galaxy_change=GALAXY_CHANGE,
    )
    evaluation = evaluate_patch_file(
        PatchFile.model_validate(doc),
        tree,
        key=("_local", "py2", "1.0"),
        collection=CollectionRef(name="mine", version="1"),
        path="patches/_local/py2/1.0.yml",
        sha256="0" * 64,
        galaxy_series="26.1",
    )
    python2to3, security, compat = evaluation.units
    assert [u.result.state if u.result else None for u in evaluation.units] == ["applied"] * 3
    assert python2to3.result is not None and security.result is not None and compat.result is not None
    # the first unit reads the caller's tree, each later one the tree the unit before it left
    assert python2to3.input_tree is tree
    assert security.input_tree is python2to3.result.tree
    assert compat.input_tree is security.result.tree
    assert evaluation.tree is compat.result.tree
    # no unit changed the tree it was given
    assert etree.tostring(tree) == before
    assert "#if $a <> 1" in str(python2to3.input_tree.getroot().findtext("command"))
    assert "#if $a != 1" in str(security.input_tree.getroot().findtext("command"))
    assert "echo $label >>" in str(security.input_tree.getroot().findtext("command"))
    assert "echo '$label' >>" in str(compat.input_tree.getroot().findtext("command"))
    assert "cat '$input1' >" in str(compat.input_tree.getroot().findtext("command"))


def test_a_unit_left_out_of_the_tool_isnt_the_next_ones_input(tmp_path: Path) -> None:
    doc = security_and_compat_doc([QUOTE_LABEL], [text_op("cat '$input1' >", "cat -- '$input1' >")])
    capped = probe_evaluation(tmp_path, doc, policy=PatchPolicy(reproducibility="identical"))
    security, compat = capped.units
    assert security.result is not None and security.result.state == "applied" and security.result.tree is not None
    assert [s.state for s in capped.states] == ["advisory", "applied"]
    # the policy kept the security unit out, so the compat unit reads the unpatched tool
    assert compat.input_tree is security.input_tree
    assert compat.input_tree is not security.result.tree


def test_a_hit_names_its_elements_tag_and_attributes_as_lxml_gives_them() -> None:
    tool = (
        '<tool xmlns:x="urn:x"><inputs><param name="a" x:hint="h" type="text"/><x:param name="b"/></inputs>'
        "<command>echo</command></tool>"
    )
    hits = evaluate("absent", tool, path="inputs/*").hits
    assert [(hit.tag, hit.attributes) for hit in hits] == [
        ("param", (("name", "a"), ("{urn:x}hint", "h"), ("type", "text"))),
        ("{urn:x}param", (("name", "b"),)),
    ]
    assert evaluate("absent", tool, path="command").hits[0].attributes == ()
    assert len({*hits, *evaluate("absent", tool, path="inputs/*").hits}) == 2


# --- every rule a unit breaks ---

CAT_DASHES = text_op("cat '$input1' >", "cat -- '$input1' >")
BREAKS_EVERY_RULE = [
    QUOTE_LABEL,
    # rewrites op 0's new text: op 0 isn't idempotent
    text_op("echo", "printf"),
    # op 3's selector matches the added mapping too
    *SANITIZER_GROWS,
    RETYPE_A,
    # takes out the earlier unit's change
    text_op("cat -- '$input1' >", "cat '$input1' >"),
]
EVERY_RULE_BROKEN = (
    UnitMismatch(MismatchReason.NOT_IDEMPOTENT, op_index=0),
    UnitMismatch(MismatchReason.SELECTOR_COUNT_CHANGED, op_index=3, matched_before=1, matched_after=2),
    UnitMismatch(
        MismatchReason.UNDOES_EARLIER_UNIT,
        op_index=5,
        classifications=("pre",),
        earlier_unit="compat",
        earlier_op_index=0,
    ),
    UnitMismatch(MismatchReason.PARAMETER_MODEL_CHANGED),
)


def test_every_rule_a_unit_breaks(tmp_path: Path) -> None:
    probe = write_tool(tmp_path / "probe.xml")
    first = [PatchOp.model_validate(CAT_DASHES).body]
    applied = evaluate_unit(probe.xml_tree, first)
    assert applied.tree is not None
    earlier = [EarlierUnit("compat", tuple(first))]
    bodies = [PatchOp.model_validate(op).body for op in BREAKS_EVERY_RULE]
    every = evaluate_unit(applied.tree, bodies, earlier, every_rule=True)
    assert (every.state, every.tree, every.detail) == ("mismatch", None, "op 0 is not idempotent")
    assert every.mismatches == EVERY_RULE_BROKEN
    assert every.mismatch == EVERY_RULE_BROKEN[0]
    assert every.parameter_model is ParameterModelComparison.CHANGED
    # without every_rule, the first rule broken only, and the parameter models aren't compared
    first_only = evaluate_unit(applied.tree, bodies, earlier)
    assert (first_only.state, first_only.detail, first_only.mismatch) == (every.state, every.detail, every.mismatch)
    assert first_only.mismatches == EVERY_RULE_BROKEN[:1]
    assert first_only.parameter_model is None


def interleaved_doc(security: List[Dict[str, Any]], compat: List[Dict[str, Any]]) -> Dict[str, Any]:
    """A mixed file with each security op after a compat one, so a unit's op indexes differ from the file's."""
    doc = security_and_compat_doc(security, compat)
    security_ops, compat_ops = doc["ops"][: len(security)], doc["ops"][len(security) :]
    filler = {**text_op("absent anchor", "x"), "kind": "compat"}
    ops: List[Dict[str, Any]] = []
    for i in range(max(len(security), len(compat))):
        ops.append(compat_ops[i] if i < len(compat) else filler)
        if i < len(security):
            ops.append(security_ops[i])
    return {**doc, "ops": ops}


@pytest.mark.parametrize("ops,mismatch,detail", MISMATCHES.values(), ids=MISMATCHES.keys())
def test_a_mismatch_op_index_names_an_op_of_its_own_unit(
    tmp_path: Path, ops: List[Dict[str, Any]], mismatch: UnitMismatch, detail: str
) -> None:
    doc = interleaved_doc(ops, [])
    evaluation = probe_evaluation(tmp_path, doc)
    security = evaluation.units[0]
    assert security.kind == "security" and security.ops == tuple(range(1, 2 * len(ops), 2))
    assert security.result is not None
    assert (security.result.mismatch, security.result.detail) == (mismatch, detail)
    for found in security.result.mismatches:
        if found.op_index is None:
            assert found.reason is MismatchReason.PARAMETER_MODEL_CHANGED
        else:
            assert doc["ops"][security.ops[found.op_index]] == {**ops[found.op_index], "kind": "security"}


def test_every_rule_op_index_names_an_op_of_its_own_unit(tmp_path: Path) -> None:
    """Every mismatch of a unit that breaks every rule: op_index names an op of that unit, earlier_op_index one of
    the earlier unit."""
    undoing: Dict[MismatchReason, Dict[str, Any]] = {}
    doc = interleaved_doc([CAT_DASHES], BREAKS_EVERY_RULE)
    evaluation = probe_evaluation(tmp_path, doc)
    security, compat = evaluation.units
    assert security.result is not None and security.result.state == "applied"
    assert compat.result is not None
    assert compat.result.mismatches == tuple(
        replace(m, earlier_unit="security") if m.earlier_unit else m for m in EVERY_RULE_BROKEN
    )
    file_ops: Dict[MismatchReason, Dict[str, Any]] = {}
    for found in compat.result.mismatches:
        if found.reason is MismatchReason.UNDOES_EARLIER_UNIT:
            assert found.op_index is not None and found.earlier_op_index is not None
            file_ops[found.reason] = doc["ops"][security.ops[found.earlier_op_index]]
            undoing[found.reason] = doc["ops"][compat.ops[found.op_index]]
        elif found.op_index is not None:
            file_ops[found.reason] = doc["ops"][compat.ops[found.op_index]]
    assert file_ops == {
        MismatchReason.NOT_IDEMPOTENT: {**QUOTE_LABEL, "kind": "compat"},
        MismatchReason.SELECTOR_COUNT_CHANGED: {**SANITIZER_GROWS[1], "kind": "compat"},
        MismatchReason.UNDOES_EARLIER_UNIT: {**CAT_DASHES, "kind": "security"},
    }
    assert undoing == {MismatchReason.UNDOES_EARLIER_UNIT: {**BREAKS_EVERY_RULE[5], "kind": "compat"}}


def test_an_undo_mismatch_names_the_classification_of_the_earlier_op() -> None:
    assert UNDOES_THE_SECURITY_UNIT["classification"][1].classification == "pre"
    assert UNDOES_THE_SECURITY_UNIT["neither"][1].classification == "neither"
    # earlier_op_index, not op_index, names the op for this reason
    assert replace(UNDOES_THE_SECURITY_UNIT["neither"][1], op_index=1).classification == "neither"


@pytest.mark.parametrize(
    "ops,mismatch",
    [
        pytest.param(
            [NO_ANCHOR, text_op("echo", "printf")],
            UnitMismatch(MismatchReason.OP_DOES_NOT_APPLY, op_index=0, classifications=("neither", "pre")),
            id="op_does_not_apply",
        ),
        pytest.param(
            [QUOTE_LABEL, text_op("$label >>", "${label} >>"), RETYPE_A],
            MISMATCHES["no_longer_applies"][1],
            id="no_longer_applies",
        ),
    ],
)
def test_a_unit_whose_ops_dont_all_apply_breaks_that_rule_only(
    tmp_path: Path, ops: List[Dict[str, Any]], mismatch: UnitMismatch
) -> None:
    probe = write_tool(tmp_path / "probe.xml")
    every = evaluate_unit(probe.xml_tree, [PatchOp.model_validate(op).body for op in ops], every_rule=True)
    assert (every.mismatch, every.mismatches, every.parameter_model) == (mismatch, (mismatch,), None)


def test_evaluate_patch_file_lists_every_rule_by_default(tmp_path: Path) -> None:
    doc = security_doc(
        *[{**op, "kind": "security"} for op in BREAKS_EVERY_RULE[:-1]],
        {**CAT_DASHES, "kind": "compat"},
        kind="mixed",
        needed_from="26.1",
        galaxy_change=GALAXY_CHANGE,
        upstream=[{**UPSTREAM, "kind": "security"}],
    )
    every = probe_evaluation(tmp_path, doc)
    security = every.units[0].result
    assert security is not None
    assert security.mismatches == EVERY_RULE_BROKEN[:2] + EVERY_RULE_BROKEN[3:]
    first_only = probe_evaluation(tmp_path / "first", doc, every_rule=False)
    first = first_only.units[0].result
    assert first is not None and first.mismatches == EVERY_RULE_BROKEN[:1]
    assert every.states == first_only.states
    assert [s.state for s in every.states] == ["mismatch", "applied"]


# --- evaluating ops without a patch file ---


def unit_outcome(unit: UnitEvaluation) -> Tuple[Any, ...]:
    """A unit's evaluation with its trees as text, so two evaluations compare."""
    result = unit.result
    outcome = None
    if result is not None:
        tree = etree.tostring(result.tree) if result.tree is not None else None
        outcome = (result.state, result.detail, result.mismatch, result.mismatches, result.parameter_model, tree)
    return (unit.kind, unit.ops, etree.tostring(unit.input_tree), outcome)


def evaluate_file_ops(patch: PatchFile, tree: Any, **kwds: Any) -> OpsEvaluation:
    """evaluate_ops on a valid file's ops, with what the file says about them."""
    return evaluate_ops(
        patch.ops or [],
        tree,
        kind=patch.kind,
        needed_from=patch.needed_from,
        script_sha256=patch.script_sha256,
        **kwds,
    )


OPS_CONFIGS = {
    "default": {},
    "series_26_0": {"galaxy_series": "26.0"},
    "series_26_1": {"galaxy_series": "26.1"},
    "no_tool_directory": {"tool_dir": None},
    "first_rule_only": {"every_rule": False},
}


@pytest.mark.parametrize("config", OPS_CONFIGS.values(), ids=OPS_CONFIGS.keys())
@pytest.mark.parametrize("doc,tool", EVALUATED_FILES.values(), ids=EVALUATED_FILES.keys())
def test_evaluate_ops_gives_evaluate_patch_files_units(
    tmp_path: Path, doc: Dict[str, Any], tool: str, config: Dict[str, Any]
) -> None:
    tool_path = with_guard_script(tmp_path / "tools" / "probe.xml")
    tool_path.write_text(tool)
    tree = xml_source(tool_path).xml_tree
    before = etree.tostring(tree)
    kwds = {"tool_dir": str(tool_path.parent), **config}
    patch = PatchFile.model_validate(doc)
    evaluation = probe_evaluation(tmp_path, doc, tool, policy=PatchPolicy(), **kwds)
    ops = evaluate_file_ops(patch, tree, **kwds)
    assert isinstance(ops, OpsEvaluation) and isinstance(ops.units, tuple)
    assert [unit_outcome(u) for u in ops.units] == [unit_outcome(u) for u in evaluation.units]
    assert (ops.tree is None) == (evaluation.tree is None)
    if ops.tree is not None and evaluation.tree is not None:
        assert etree.tostring(ops.tree) == etree.tostring(evaluation.tree)
    assert ops.script_guard == evaluation.script_guard
    assert etree.tostring(tree) == before


def test_evaluate_ops_and_evaluate_patch_file_share_one_unit_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []
    original = patch_database._unit_loop

    def counting(*args: Any, **kwargs: Any) -> Any:
        calls.append(len(args[0]))
        return original(*args, **kwargs)

    monkeypatch.setattr(patch_database, "_unit_loop", counting)
    doc = security_and_compat_doc([QUOTE_LABEL], [text_op("a", "b")])
    probe_evaluation(tmp_path, doc)
    evaluate_file_ops(PatchFile.model_validate(doc), write_tool(tmp_path / "probe.xml").xml_tree)
    db = load_db(write_collection(tmp_path / "c", {LOCAL_PROBE: doc}))
    db.apply_patches(write_tool(tmp_path / "tools" / "probe.xml"))
    assert calls == [2, 2, 2]


def test_evaluate_ops_takes_ops_of_a_file_that_isnt_valid_yet(tmp_path: Path) -> None:
    # no format_version, upstream, reproducibility or reproducibility_doc: not a patch file yet
    draft = {"kind": "security", "ops": [QUOTE_LABEL]}
    assert validate_patch_data(draft).patch is None
    tree = write_tool(tmp_path / "probe.xml").xml_tree
    evaluation = evaluate_ops([PatchOp.model_validate(op) for op in draft["ops"]], tree, kind="security")
    (unit,) = evaluation.units
    assert (unit.kind, unit.ops, unit.input_tree) == ("security", (0,), tree)
    assert unit.result is not None and unit.result.state == "applied"
    assert evaluation.tree is unit.result.tree
    assert evaluation.tree is not None
    assert "echo '$label' >>" in str(evaluation.tree.getroot().findtext("command"))
    assert evaluation.script_guard is None


def test_evaluate_ops_units_index_the_ops_given(tmp_path: Path) -> None:
    ops = [
        PatchOp.model_validate({**CAT_DASHES, "kind": "compat"}),
        PatchOp.model_validate({**NO_ANCHOR, "kind": "security"}),
        PatchOp.model_validate(QUOTE_LABEL),
    ]
    evaluation = evaluate_ops(ops, write_tool(tmp_path / "probe.xml").xml_tree, kind="security")
    assert [(u.kind, u.ops) for u in evaluation.units] == [("security", (1, 2)), ("compat", (0,))]
    security, compat = (u.result for u in evaluation.units)
    assert security is not None and security.mismatch is not None
    assert evaluation.units[0].ops[security.mismatch.op_index or 0] == 1
    # the security unit mismatched, so the compat unit reads the unpatched tool, applies, and is the tool
    assert compat is not None and compat.state == "applied" and evaluation.tree is compat.tree


def test_evaluate_ops_gates_compat_ops_by_needed_from(tmp_path: Path) -> None:
    tree = write_tool(tmp_path / "probe.xml").xml_tree
    compat = PatchOp.model_validate(CAT_DASHES)
    own = PatchOp.model_validate({**CAT_DASHES, "needed_from": "26.0"})

    def compat_ops(ops: List[PatchOp], **kwds: Any) -> Tuple[int, ...]:
        (unit,) = evaluate_ops(ops, tree, kind="compat", **kwds).units
        return unit.ops

    # the default needed_from stands for the file's, for an op without its own
    assert compat_ops([compat], needed_from="26.2", galaxy_series="26.1") == ()
    assert compat_ops([compat], needed_from="26.1", galaxy_series="26.1") == (0,)
    assert compat_ops([own], needed_from="26.2", galaxy_series="26.1") == (0,)
    # without a series every op runs; without a needed_from a compat op runs on every series
    assert compat_ops([compat], needed_from="26.2") == (0,)
    assert compat_ops([compat], galaxy_series="26.0") == (0,)
    # only compat ops are gated
    security = PatchOp.model_validate({**QUOTE_LABEL, "needed_from": "26.2"})
    (unit,) = evaluate_ops([security], tree, kind="security", galaxy_series="26.0").units
    assert unit.ops == (0,) and unit.result is not None and unit.result.state == "applied"
    skipped = evaluate_ops([compat], tree, kind="compat", needed_from="26.2", galaxy_series="26.1")
    assert skipped.units == (UnitEvaluation("compat", (), None, tree),) and skipped.tree is None


def test_evaluate_ops_takes_every_applied_unit(tmp_path: Path) -> None:
    doc = security_doc(QUOTE_LABEL, reproducibility="ordinary_inputs")
    capped = probe_evaluation(tmp_path, doc, policy=PatchPolicy(reproducibility="identical"))
    assert capped.tree is None
    evaluation = evaluate_file_ops(PatchFile.model_validate(doc), write_tool(tmp_path / "probe.xml").xml_tree)
    (unit,) = evaluation.units
    assert unit.result is not None and evaluation.tree is unit.result.tree is not None


def test_evaluate_ops_without_ops(tmp_path: Path) -> None:
    assert evaluate_ops([], write_tool(tmp_path / "probe.xml").xml_tree) == OpsEvaluation(None, (), None)


@pytest.mark.parametrize(
    "ops,kwds,message",
    [
        pytest.param([QUOTE_LABEL], {}, "op 0 needs kind: no default kind is given", id="no_kind"),
        pytest.param(
            [{**QUOTE_LABEL, "kind": "security"}, CAT_DASHES],
            {"kind": "mixed"},
            "op 1 needs kind: no default kind is given",
            id="mixed_gives_no_kind",
        ),
        pytest.param([QUOTE_LABEL], {"kind": "fix"}, "kind must be one of", id="unknown_kind"),
        pytest.param(
            [QUOTE_LABEL], {"kind": "security", "needed_from": "26"}, "needed_from must be a release series", id="nf"
        ),
        pytest.param(
            [QUOTE_LABEL], {"kind": "security", "galaxy_series": "x"}, "galaxy_series must be a release series", id="gs"
        ),
    ],
)
def test_evaluate_ops_refuses(tmp_path: Path, ops: List[Dict[str, Any]], kwds: Dict[str, Any], message: str) -> None:
    tree = write_tool(tmp_path / "probe.xml").xml_tree
    with pytest.raises(ValueError, match=message):
        evaluate_ops([PatchOp.model_validate(op) for op in ops], tree, **kwds)


def test_evaluate_ops_checks_the_script_guard(tmp_path: Path) -> None:
    tool_path = with_guard_script(tmp_path / "tools" / "probe.xml")
    tool_path.write_text(PROBE_TOOL)
    tree = xml_source(tool_path).xml_tree
    ops = [PatchOp.model_validate(QUOTE_LABEL)]
    guard = ScriptGuard.model_validate(SCRIPT_GUARD)
    matched = evaluate_ops(ops, tree, kind="security", script_sha256=guard, tool_dir=str(tool_path.parent))
    assert matched.script_guard == ScriptGuardResult(None, ScriptGuardOutcome.MATCH) and matched.tree is not None
    unknown = evaluate_ops(ops, tree, kind="security", script_sha256=guard)
    assert unknown.script_guard is not None and unknown.script_guard.outcome is ScriptGuardOutcome.UNKNOWN
    (unit,) = unknown.units
    assert unit.result is not None and unit.result.mismatches == (UnitMismatch(MismatchReason.SCRIPT_GUARD),)
    assert unknown.tree is None


# --- classifying and applying ops without the unit rules ---


def bodies_of(*ops: Dict[str, Any]) -> List[Any]:
    return [PatchOp.model_validate(op).body for op in ops]


def test_classify_and_apply_gives_the_tree_an_applied_unit_gives(tmp_path: Path) -> None:
    tree = write_tool(tmp_path / "probe.xml").xml_tree
    before = etree.tostring(tree)
    bodies = bodies_of(QUOTE_LABEL, CAT_DASHES)
    unit = evaluate_unit(tree, bodies)
    assert unit.state == "applied" and unit.tree is not None
    applied = classify_and_apply(tree, bodies)
    assert isinstance(applied, OpsApplication) and isinstance(applied.ops, tuple)
    assert etree.tostring(applied.tree) == etree.tostring(unit.tree)
    assert applied.ops == (
        OpApplication("pre", ("/tool/command",), 1),
        OpApplication("pre", ("/tool/command",), 1),
    )
    assert all(op.applied for op in applied.ops)
    assert etree.tostring(tree) == before


@pytest.mark.parametrize("name", ["not_idempotent", "selector_count_changed", "parameter_model_changed"])
def test_classify_and_apply_gives_the_tree_when_a_unit_rule_breaks(tmp_path: Path, name: str) -> None:
    ops, mismatch, _ = MISMATCHES[name]
    tree = write_tool(tmp_path / "probe.xml").xml_tree
    bodies = bodies_of(*ops)
    assert evaluate_unit(tree, bodies).mismatch == mismatch
    applied = classify_and_apply(tree, bodies)
    assert [op.classification for op in applied.ops] == ["pre"] * len(ops)
    # the tree every op applied to, in turn
    expected = copy.deepcopy(tree)
    for body in bodies:
        engine.apply_op(expected.getroot(), body)
    assert etree.tostring(applied.tree) == etree.tostring(expected)


def test_classify_and_apply_counts_what_each_selector_matches(tmp_path: Path) -> None:
    tree = write_tool(tmp_path / "probe.xml").xml_tree
    applied = classify_and_apply(tree, bodies_of(*SANITIZER_GROWS))
    sanitizer = "/tool/inputs/param[2]/sanitizer"
    assert applied.ops == (
        OpApplication("pre", (sanitizer,), 1),
        # the first op added the element the second op's selector also matches
        OpApplication("pre", (f"{sanitizer}/valid", f"{sanitizer}/mapping"), 2),
    )
    sanitizer_element = applied.tree.getroot().find("inputs/param[2]/sanitizer")
    assert sanitizer_element is not None and [e.tag for e in sanitizer_element] == ["valid", "mapping"]


def test_classify_and_apply_passes_over_ops_that_dont_apply(tmp_path: Path) -> None:
    tree = write_tool(tmp_path / "probe.xml").xml_tree
    applied = classify_and_apply(tree, bodies_of(NO_ANCHOR, QUOTE_LABEL, UNQUOTE, text_op("$label >>", "${label} >>")))
    assert [(op.classification, op.applied, op.matched_after) for op in applied.ops] == [
        ("neither", False, None),
        ("pre", True, 1),
        # already applied
        ("post", False, None),
        # each op is classified on the tree the ops before it left: QUOTE_LABEL took away its anchor
        ("neither", False, None),
    ]
    assert [op.matched for op in applied.ops] == [("/tool/command",)] * 4
    assert "echo '$label' >>" in str(applied.tree.getroot().findtext("command"))
    # a selector that matches nothing
    (missing,) = classify_and_apply(tree, bodies_of(text_op("a", "b", path="stdio"))).ops
    assert missing == OpApplication("neither", ())


def test_classify_and_apply_returns_a_copy(tmp_path: Path) -> None:
    tree = write_tool(tmp_path / "probe.xml").xml_tree
    nothing = classify_and_apply(tree, [])
    assert nothing.ops == () and nothing.tree is not tree
    assert etree.tostring(nothing.tree) == etree.tostring(tree)
    neither = classify_and_apply(tree, bodies_of(NO_ANCHOR))
    assert neither.tree is not tree and etree.tostring(neither.tree) == etree.tostring(tree)
    assert hash(neither.ops) == hash(classify_and_apply(tree, bodies_of(NO_ANCHOR)).ops)


def test_classify_and_apply_and_units_apply_ops_with_the_same_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []
    original = engine._apply_if_pre

    def counting(root: Any, body: Any) -> Any:
        calls.append(body)
        return original(root, body)

    monkeypatch.setattr(engine, "_apply_if_pre", counting)
    tree = write_tool(tmp_path / "probe.xml").xml_tree
    bodies = bodies_of(QUOTE_LABEL, CAT_DASHES)
    evaluate_unit(tree, bodies)
    classify_and_apply(tree, bodies)
    assert calls == bodies + bodies
