"""The findings page: its claims hold for the review of the spec tools, and the committed page is current."""

import os

import pytest

from galaxy.tool_util.security.spec import load_cases
from galaxy.tool_util.security.spec.finding_docs import (
    doc_problems,
    FindingDoc,
    findings_markdown,
    FixExample,
    load_finding_docs,
)
from galaxy.util import galaxy_directory

CASES = load_cases()
DOCS = load_finding_docs()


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


def test_every_code_needs_docs():
    docs = {code: doc for code, doc in DOCS.items() if code != "shell-injection"}
    assert doc_problems(docs, CASES) == ["shell-injection: no docs"]


def test_page_is_current():
    path = os.path.join(galaxy_directory(), "doc", "source", "admin", "tool_security_findings.md")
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
