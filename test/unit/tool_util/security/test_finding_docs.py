"""The findings page and the account of what the review is unsure about: their claims hold for the review of the
spec tools, and the committed docs are current."""

import os

import pytest

from galaxy.tool_util.security.spec import load_cases
from galaxy.tool_util.security.spec.finding_docs import (
    current_unsure_section,
    doc_problems,
    FindingDoc,
    findings_markdown,
    FixExample,
    load_finding_docs,
    load_unsure_docs,
    replace_unsure_section,
    UNSURE_BEGIN,
    UNSURE_END,
    unsure_markdown,
    unsure_problems,
)
from galaxy.util import galaxy_directory

CASES = load_cases()
DOCS = load_finding_docs()
UNSURE = load_unsure_docs()
ADMIN_DOCS = os.path.join(galaxy_directory(), "doc", "source", "admin")


def test_claims_hold():
    assert doc_problems(DOCS, CASES) == []


RAW = "raw_text_shell_injection"
SANITIZED = "sanitized_text_stays_quoted"


@pytest.mark.parametrize(
    "code, doc, problems",
    [
        # SANITIZED gets a low option-injection and nothing else; RAW also gets a high shell-injection.
        (
            "shell-injection",
            {"flagged": [SANITIZED], "severity": {"high": "h"}},
            ["the review of {s} does not report it", "no example is high"],
        ),
        (
            "option-injection",
            {"not_flagged": [SANITIZED], "flagged": [RAW], "severity": {"low": "l"}},
            ["the review of {s} reports it"],
        ),
        (
            "shell-injection",
            {"fixes": [FixExample(before=SANITIZED, after=RAW, how="")], "severity": {"high": "h"}},
            ["the review of {s} does not report it", "the review of {r} reports it", "no example is high"],
        ),
        ("shell-injection", {"flagged": ["no_such_case"]}, ["no case no_such_case"]),
        ("shell-injection", {}, ["no case shows it, and no_example does not say why"]),
        (
            "shell-injection",
            {"flagged": [RAW], "severity": {"high": "h"}, "no_example": "none"},
            ["no_example, but cases show it"],
        ),
        ("shell-injection", {"flagged": [RAW]}, ["an example is high, which the docs do not explain"]),
        ("shell-injection", {"flagged": [RAW], "severity": {"high": "h", "low": "l"}}, ["no example is low"]),
        ("shell-injection", {"flagged": [RAW], "severity": {"hihg": "h", "high": "h"}}, ["hihg is not a severity"]),
        (
            "uncheckable-rewrites",
            {"no_example": "none", "severity": {"high": "h"}},
            ["an uncheckable code has no severity"],
        ),
        ("shell-injektion", {"flagged": [RAW]}, ["not a code of the review", "the review of {r} does not report it"]),
    ],
)
def test_false_claims_are_problems(code, doc, problems):
    docs = {**DOCS, code: FindingDoc(meaning="m", fix="f", **doc)}
    expected = [f"{code}: " + p.format(s=SANITIZED, r=RAW) for p in problems]
    assert sorted(doc_problems(docs, CASES)) == sorted(expected)


CP = {"cp": "path_traversal", "ln": "path_traversal_ln_mv", "mv": "path_traversal_ln_mv"}


@pytest.mark.parametrize(
    "claims, extra, problems",
    [
        ({k: v for k, v in CP.items() if k != "ln"}, {}, ["no case shows `ln`, which the description names"]),
        (
            {**CP, "rsync": "path_traversal"},
            {},
            ["the description does not name `rsync`", "path_traversal does not show `rsync`"],
        ),
        ({**CP, "ln": "path_traversal"}, {}, ["path_traversal does not show `ln`"]),
        ({**CP, "cp": "template_stat"}, {}, ["the review of template_stat, which shows `cp`, does not report it"]),
        ({**CP, "cp": "gap_write_option"}, {}, ["gap_write_option is a known gap, not an example"]),
        (CP, {"not_flagged": ["gap_read_operand"]}, ["gap_read_operand is a known gap, not an example"]),
    ],
)
def test_false_shape_claims_are_problems(claims, extra, problems):
    doc = DOCS["path-traversal"].model_copy(update={"claims": claims, **extra})
    expected = [f"path-traversal: {p}" for p in problems]
    assert sorted(doc_problems({**DOCS, "path-traversal": doc}, CASES)) == sorted(expected)


def test_every_code_needs_docs():
    docs = {code: doc for code, doc in DOCS.items() if code != "shell-injection"}
    assert doc_problems(docs, CASES) == ["shell-injection: no docs"]


def test_page_is_current():
    path = os.path.join(ADMIN_DOCS, "tool_security_findings.md")
    if not os.path.exists(path):
        pytest.skip("Galaxy's docs are not next to this package")
    with open(path) as fh:
        assert fh.read() == findings_markdown(DOCS, CASES), (
            "regenerate with python -m galaxy.tool_util.security.spec.finding_docs > " + path
        )


def test_finding_docs_are_packaged():
    path = os.path.join(galaxy_directory(), "packages", "tool_util", "MANIFEST.in")
    if not os.path.exists(path):
        pytest.skip("Galaxy's packages are not next to this package")
    with open(path) as fh:
        assert "include src/galaxy/tool_util/security/spec/finding_docs.yml\n" in fh.read()


def test_unsure_claims_hold():
    assert unsure_problems(UNSURE, DOCS, CASES) == []


NOT_ANALYSED = "parts of it were not analysed"


def _unsure(**changes):
    return UNSURE.model_copy(update=changes)


def _reason(why, examples):
    reason = next(r for r in UNSURE.reasons if r.why == NOT_ANALYSED)
    return reason.model_copy(update={"why": why, "examples": examples})


@pytest.mark.parametrize(
    "changes, problems",
    [
        # SANITIZED gets no unchecked location; template_code gets one, not analysed, and uncheckable-template-code.
        (
            {"reasons": [_reason(NOT_ANALYSED, [SANITIZED]), *UNSURE.reasons[1:]]},
            [f"the review of {SANITIZED} lists no location as unchecked for {NOT_ANALYSED!r}"],
        ),
        ({"reasons": UNSURE.reasons[1:]}, [f"no entry for the reason {NOT_ANALYSED!r}"]),
        (
            {"reasons": [_reason("it was too long", ["template_code"]), *UNSURE.reasons[1:]]},
            [
                f"no entry for the reason {NOT_ANALYSED!r}",
                "'it was too long' is not a reason the review gives",
                "the review of template_code lists no location as unchecked for 'it was too long'",
            ],
        ),
        ({"reasons": [_reason(NOT_ANALYSED, []), *UNSURE.reasons[1:]]}, [f"no case shows {NOT_ANALYSED!r}"]),
        (
            {"codes": {**UNSURE.codes, "uncheckable-rewrites": ["template_code"]}},
            ["the review of template_code does not give uncheckable-rewrites"],
        ),
        (
            {"codes": {**UNSURE.codes, "uncheckable-rewrites": []}},
            ["no case gives uncheckable-rewrites, and its finding docs do not say why"],
        ),
        (
            {"codes": {code: found for code, found in UNSURE.codes.items() if code != "uncheckable-rewrites"}},
            ["no entry for uncheckable-rewrites"],
        ),
        (
            {"codes": {**UNSURE.codes, "uncheckable-everything": []}},
            [
                "uncheckable-everything is not an uncheckable code",
                "no case gives uncheckable-everything, and its finding docs do not say why",
            ],
        ),
        (
            {"followed": ["template_code", SANITIZED]},
            [
                "the review of template_code lists a location as unchecked",
                f"the review of {SANITIZED} reports no template code",
            ],
        ),
        ({"followed": ["no_such_case"]}, ["no case no_such_case"]),
        (
            {"kinds": {kind: row for kind, row in UNSURE.kinds.items() if kind != "sure"}},
            ["no kind sure"],
        ),
    ],
)
def test_false_unsure_claims_are_problems(changes, problems):
    assert sorted(unsure_problems(_unsure(**changes), DOCS, CASES)) == sorted(f"unsure: {p}" for p in problems)


def _without_designs():
    kinds = {
        kind: row.model_copy(update={"per_job": None, "after_patching": None}) for kind, row in UNSURE.kinds.items()
    }
    designs = UNSURE.designs.model_copy(update={"per_job": None, "after_patching": None})
    return _unsure(kinds=kinds, designs=designs, notes=[])


def test_a_branch_without_the_designs_renders_the_review_column_only():
    unsure = _without_designs()
    assert unsure_problems(unsure, DOCS, CASES) == []
    section = unsure_markdown(unsure, DOCS, CASES)
    assert f"| | {UNSURE.designs.review} |\n| --- | --- |" in section
    assert UNSURE.designs.per_job not in section


def test_a_kind_must_describe_each_design():
    unsure = _unsure(kinds={**UNSURE.kinds, "sure": UNSURE.kinds["sure"].model_copy(update={"per_job": None})})
    assert unsure_problems(unsure, DOCS, CASES) == [
        "unsure: sure and the designs disagree on whether per_job is described"
    ]


def test_unsure_section_is_current():
    path = os.path.join(ADMIN_DOCS, "tool_security_review.md")
    if not os.path.exists(path):
        pytest.skip("Galaxy's docs are not next to this package")
    with open(path) as fh:
        assert current_unsure_section(fh.read()) == unsure_markdown(UNSURE, DOCS, CASES), (
            "regenerate with python -m galaxy.tool_util.security.spec.finding_docs --unsure " + path
        )


def test_the_section_lists_every_known_gap():
    section = unsure_markdown(UNSURE, DOCS, CASES)
    gaps = [case_id for case_id, case in CASES.items() if case.review.known_gap is not None]
    assert gaps and all(f"**Known gap: `{case_id}`.**" in section for case_id in gaps)


def test_replace_unsure_section_keeps_the_rest():
    text = f"before\n{UNSURE_BEGIN}\nold\n{UNSURE_END}\nafter\n"
    assert replace_unsure_section(text, "new") == "before\nnew\nafter\n"


def test_unsure_docs_are_packaged():
    path = os.path.join(galaxy_directory(), "packages", "tool_util", "MANIFEST.in")
    if not os.path.exists(path):
        pytest.skip("Galaxy's packages are not next to this package")
    with open(path) as fh:
        assert "include src/galaxy/tool_util/security/spec/unsure_docs.yml\n" in fh.read()
