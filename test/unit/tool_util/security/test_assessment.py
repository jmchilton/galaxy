import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from galaxy.tool_util.parser import get_tool_source
from galaxy.tool_util.parser.interface import ToolSource
from galaxy.tool_util.patches import (
    AdvisoryInfo,
    load_tool_patch_database,
    PatchState,
    ToolPatchDatabase,
    ToolPatchInfo,
)
from galaxy.tool_util.security import (
    assessment as assessment_module,
    review_tool_source,
)
from galaxy.tool_util.security.assessment import (
    assess_tool_source,
    assessment,
    ASSESSMENT_FORMAT_VERSION,
    BELOW_THRESHOLD,
    code_catalog,
    finding_identity,
    FindingModel,
    outstanding_advisories,
    outstanding_rules,
    refusable_rules,
    REFUSED,
    review_model,
    rule_catalog,
    summarize,
    ToolAssessment,
    ToolIdentity,
    WOULD_REFUSE,
)
from galaxy.tool_util.security.classify import (
    classify,
    Uncheckable,
)
from galaxy.tool_util.security.patch_review import (
    finding_match,
    report_dict,
    review_patches,
)
from galaxy.tool_util.security.refusal import StaticReview
from galaxy.tool_util.security.report import sorted_refs
from galaxy.tool_util.security.rules import (
    Rule,
    VULNERABILITY_RULES,
)
from galaxy.tool_util.security.spec import tool_path as spec_tool_path
from galaxy.tool_util.unittest_utils import functional_test_tool_path
from galaxy.tool_util.unittest_utils.tool_patches import (
    replace_text_op,
    security_patch,
    write_collection,
)

TOOL = functional_test_tool_path("identifier_single_unsanitized.xml")
KEY_FILE = "_local/identifier_single_unsanitized/1.0.0.yml"
ECHO = "echo 'identifier $input1.element_identifier' > 'output1';"
DOC = "Jobs whose input identifier held other characters than letters, digits, '_', '-' and '.' now print them as '_'."
CLEANING = security_patch(
    [
        replace_text_op(
            "command",
            ECHO,
            "#import re\n"
            '#set $clean_identifier = $re.sub(r"[^\\w.-]", "_", str($input1.element_identifier))\n'
            "echo 'identifier $clean_identifier' > 'output1';",
        )
    ],
    "unusual_inputs",
    DOC,
)
MISMATCHED = security_patch([replace_text_op("command", "no such text", "other text")], "unusual_inputs", DOC)
# The value chooses the program to run: command-position, high, and letters alone can be code.
COMMAND_TOOL = """<tool id="command_value" name="command_value" version="1.0">
    <command><![CDATA[$x > '$out']]></command>
    <inputs><param name="x" type="text" value="a"/></inputs>
    <outputs><data name="out" format="txt"/></outputs>
</tool>
"""
IDENTITY = ToolIdentity(tool_id="cat1", version="1.0")
RICHER_TOOLS = [spec_tool_path(name) for name in ("stray_quote.xml", "template_code.xml", "reflection_getattr.xml")]


def _db(tmp_path: Path, files: dict[str, Any]) -> ToolPatchDatabase:
    return load_tool_patch_database([str(write_collection(tmp_path / "c", files))])


def _state(state: str, kind: str = "security", advisory: AdvisoryInfo | None = None, **fields: Any) -> PatchState:
    return PatchState.model_validate(
        {
            "state": state,
            "kind": kind,
            "key": "_local/cat1/1.0",
            "collection": {"name": "test-patches", "version": "1"},
            "path": "patches/_local/cat1/1.0.yml",
            "digest": "d" * 64,
            "advisory": advisory,
            **fields,
        }
    )


def _advisory(vulnerable: Any) -> AdvisoryInfo:
    return AdvisoryInfo(code="partial_fix", action="upgrade", vulnerable=vulnerable)


# What Galaxy gives a mismatched security unit.
REVISION_MISMATCH_ADVISORY = AdvisoryInfo(code="revision_mismatch", action="update_revision", vulnerable="unknown")


def test_review_model_carries_the_cli_reports_findings_and_codes(tmp_path: Path) -> None:
    tool = tmp_path / "command_value.xml"
    tool.write_text(COMMAND_TOOL)
    report = review_tool_source(get_tool_source(str(tool)))
    expected = report_dict(report, classify(report))

    model = review_model(report)

    assert model.tool_id == expected["tool_id"] == "command_value"
    assert model.max_severity == expected["max_severity"] == "high"
    fields = ("rule", "kind", "severity", "message", "location", "line", "more_lines", "expr", "source", "context")
    assert [{k: getattr(f, k) for k in fields} for f in model.findings] == [
        {k: f[k] for k in fields} for f in expected["findings"]
    ]
    assert [f.breakout for f in model.findings] == [f["breakout"] for f in expected["findings"]]
    assert all({p.param for p in f.refs if p.param} == set(m.params) for f, m in zip(report.sorted(), model.findings))
    assert [code.code for code in model.codes] == expected["codes"] == [Uncheckable.LETTERS_ARE_CODE]
    assert model.codes[0].reason == classify(report).reasons[Uncheckable.LETTERS_ARE_CODE]
    assert model.uncheckable_locations == expected["uncheckable_locations"]
    assert model.unanalyzed == expected["unanalyzed"]


def test_finding_params_name_the_inputs_read() -> None:
    model = review_model(review_tool_source(get_tool_source(TOOL)))
    (shell,) = [f for f in model.findings if f.rule == "shell-injection"]
    assert shell.params == ["input1"]
    assert shell.checkable and "'" in shell.breakout


SEVERITIES = {"template-exec": "critical", "shell-injection": "high", "argument-injection": "medium"}


@pytest.mark.parametrize(
    "threshold, over",
    [
        ("critical", {"template-exec"}),
        ("high", {"template-exec", "shell-injection"}),
        ("medium", {"template-exec", "shell-injection", "argument-injection"}),
        ("low", {"template-exec", "shell-injection", "argument-injection"}),
    ],
)
@pytest.mark.parametrize("refusing", [True, False], ids=["refusing", "reporting"])
def test_dispositions_follow_the_threshold(threshold: str, over: set[str], refusing: bool) -> None:
    dispositions = outstanding_rules({**SEVERITIES, "capability-container": "info"}, threshold, refusing)
    expected = dict.fromkeys(over, REFUSED if refusing else WOULD_REFUSE)
    assert dispositions == {
        **dict.fromkeys((*SEVERITIES, "capability-container"), BELOW_THRESHOLD),
        **expected,
    }
    # The rules refusal refuses are exactly the refused ones.
    review = StaticReview(severities=SEVERITIES, version="1")
    refused = [rule for rule, d in dispositions.items() if d == REFUSED]
    assert sorted(review.refused_rules(threshold)) == (sorted(refused) if refusing else sorted(over))


@pytest.mark.parametrize(
    "state, outstanding",
    [
        (_state("mismatch", advisory=_advisory("unknown")), True),
        (_state("mismatch"), True),
        (_state("advisory", advisory=_advisory(True)), True),
        (_state("advisory", kind="compat", advisory=_advisory("unknown")), True),
        (_state("advisory", kind="compat", advisory=_advisory(None)), False),
        (_state("mismatch", kind="compat", advisory=_advisory(None)), False),
        (_state("mismatch", kind="python2to3"), False),
        # Applied, the advisory describes what the ops leave.
        (_state("applied", advisory=_advisory(True)), True),
        (_state("applied", advisory=_advisory("unknown")), True),
        (_state("applied", kind="compat", advisory=_advisory(None)), False),
        (_state("applied"), False),
        (_state("already_applied"), False),
        # Skipped: for another Galaxy release.
        (_state("skipped"), False),
        # A collection's checks find what its patch fixes still in the loaded tool.
        (_state("exposed", checks="failed", failed_checks=["The text reaches the shell."]), True),
        (_state("applied", checks="passed"), False),
        # A mismatch whose file's checks pass: the tool was fixed some other way. The checks settle the generated
        # advisory's unknown; an advisory that says the tool is vulnerable still counts.
        (_state("mismatch", advisory=REVISION_MISMATCH_ADVISORY, checks="passed"), False),
        (_state("mismatch", checks="passed"), False),
        (_state("mismatch", advisory=REVISION_MISMATCH_ADVISORY, checks="failed", failed_checks=["Reason."]), True),
        (_state("mismatch", advisory=_advisory(True), checks="passed"), True),
        (_state("shadowed", checks="passed"), False),
        # Checks this Galaxy can't read don't run, so they don't show the tool was fixed some other way.
        (_state("mismatch", advisory=REVISION_MISMATCH_ADVISORY, checks="unreadable", unreadable_checks=["R."]), True),
        (_state("applied", checks="unreadable", unreadable_checks=["check 1"]), False),
    ],
    ids=[
        "security_mismatch",
        "security_mismatch_without_advisory",
        "vulnerable_advisory",
        "unknown_compat_advisory",
        "compat_advisory",
        "compat_mismatch",
        "python2to3_mismatch",
        "applied_vulnerable_advisory",
        "applied_unknown_advisory",
        "applied_compat_advisory",
        "applied",
        "already_applied",
        "skipped",
        "exposed",
        "applied_checks_passed",
        "mismatch_checks_passed",
        "mismatch_checks_passed_without_advisory",
        "mismatch_checks_failed",
        "mismatch_checks_passed_vulnerable_advisory",
        "shadowed",
        "mismatch_checks_unreadable",
        "applied_checks_unreadable",
    ],
)
def test_outstanding_advisories(state: PatchState, outstanding: bool) -> None:
    assert outstanding_advisories(ToolPatchInfo(states=[state])) == ([state] if outstanding else [])


def test_a_mismatch_whose_checks_pass_leaves_the_other_states_outstanding() -> None:
    mismatch = _state("mismatch", advisory=REVISION_MISMATCH_ADVISORY, checks="passed")
    advisory = _state("advisory", advisory=_advisory(True), checks="passed")
    exposed = _state("exposed", checks="failed", failed_checks=["The text reaches the shell."])
    assert outstanding_advisories(ToolPatchInfo(states=[mismatch, advisory, exposed])) == [advisory, exposed]


def test_no_patch_no_advisories() -> None:
    assert outstanding_advisories(None) == []


@pytest.mark.parametrize(
    "review, exclusion, status",
    [
        (None, None, "not_reviewed"),
        (StaticReview(error="RecursionError", version="1"), None, "review_failed"),
        (StaticReview(severities={"shell-injection": "high"}, version="1"), None, "reviewed"),
        (StaticReview(severities={"shell-injection": "high"}, version="1"), "it is an interactive tool", "excluded"),
    ],
)
def test_status(review: StaticReview | None, exclusion: str | None, status: str) -> None:
    result = assessment(IDENTITY, patch=None, review=review, exclusion=exclusion, refusing=True)
    assert result.status == status
    assert result.exclusion == exclusion
    if status != "reviewed":
        # Nothing outstanding: no review, a failed one, or a tool the reviews leave out.
        assert (result.severities, result.dispositions, result.refused_rules) == ({}, {}, [])
    assert result.error == (review.error if review and status == "review_failed" else None)


def test_refused_rules_only_when_refusing() -> None:
    review = StaticReview(severities={"shell-injection": "high", "option-injection": "low"}, codes=["c"], version="1")
    refusing = assessment(IDENTITY, patch=None, review=review, refusing=True)
    assert refusing.refused_rules == ["shell-injection"]
    assert refusing.max_severity == "high"
    assert refusing.codes == ["c"]
    assert refusing.review_version == "1"
    reporting = assessment(IDENTITY, patch=None, review=review, refusing=False)
    assert reporting.refused_rules == []
    assert reporting.dispositions == {"option-injection": BELOW_THRESHOLD, "shell-injection": WOULD_REFUSE}


def test_assess_tool_source_without_patches() -> None:
    result = assess_tool_source(get_tool_source(TOOL))
    assert (result.tool_id, result.version, result.status) == ("identifier_single_unsanitized", "1.0.0", "reviewed")
    assert result.config_file == TOOL
    assert result.dispositions["shell-injection"] == WOULD_REFUSE
    assert result.review is not None and "shell-injection" in {f.rule for f in result.review.findings}
    assert (result.patches, result.patch_review) == ([], None)


def test_assess_tool_source_reviews_before_and_after_the_patch(tmp_path: Path) -> None:
    result = assess_tool_source(get_tool_source(TOOL), patch_db=_db(tmp_path, {KEY_FILE: CLEANING}), refusing=True)
    assert [s.state for s in result.patches] == ["applied"]
    assert "shell-injection" not in result.severities
    assert result.refused_rules == []
    assert result.patch_review is not None
    assert "shell-injection" in {f.rule for f in result.patch_review.cleared}
    assert "shell-injection" in {f.rule for f in result.patch_review.before.findings}
    assert result.review is not None and "shell-injection" not in {f.rule for f in result.review.findings}
    assert result.advisories_outstanding == []


def test_assess_tool_source_with_a_mismatched_security_patch(tmp_path: Path) -> None:
    result = assess_tool_source(get_tool_source(TOOL), patch_db=_db(tmp_path, {KEY_FILE: MISMATCHED}))
    assert [s.state for s in result.patches] == ["mismatch"]
    assert [s.state for s in result.advisories_outstanding] == ["mismatch"]
    # Nothing applied: the patched source is the unpatched one.
    assert result.patch_review is None
    assert result.severities["shell-injection"] == "high"


def test_assess_tool_source_chooses_an_override_by_changeset(tmp_path: Path) -> None:
    shed_key = "owner/repo/identifier_single_unsanitized/1.0.0"
    guid = f"toolshed.example.org/repos/{shed_key}"
    changeset = "0123456789ab" + "0" * 28
    db = _db(tmp_path, {f"{shed_key}.yml": MISMATCHED, f"{shed_key}/@{changeset[:12]}.yml": CLEANING})
    plain = assess_tool_source(get_tool_source(TOOL), patch_db=db, guid=guid)
    at_changeset = assess_tool_source(get_tool_source(TOOL), patch_db=db, guid=guid, changeset=changeset)
    assert [s.state for s in plain.patches] == ["mismatch"]
    assert [(s.state, s.path) for s in at_changeset.patches] == [
        ("applied", f"patches/{shed_key}/@{changeset[:12]}.yml")
    ]
    assert at_changeset.guid == guid


def test_an_excluded_tool_keeps_its_review_but_nothing_is_outstanding() -> None:
    result = assess_tool_source(get_tool_source(TOOL), exclusion="it is an interactive tool", refusing=True)
    assert (result.status, result.exclusion) == ("excluded", "it is an interactive tool")
    assert result.dispositions == {}
    assert result.review is not None and result.review.findings


def test_a_review_that_raises_is_a_failed_review(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(tool_source: Any) -> Any:
        raise RecursionError("too deep")

    monkeypatch.setattr(assessment_module, "review_tool_source", fail)
    result = assess_tool_source(get_tool_source(TOOL))
    assert (result.status, result.error) == ("review_failed", "RecursionError")
    assert result.notes == ["The review raised RecursionError: too deep"]
    assert result.review is None


def test_summarize() -> None:
    applied = ToolPatchInfo(states=[_state("applied"), _state("advisory", advisory=_advisory(True))])
    tools = [
        assessment(IDENTITY, patch=None, review=None),
        assessment(IDENTITY, patch=None, review=None, exclusion="it is a CWL tool"),
        assessment(IDENTITY, patch=applied, review=StaticReview(severities={"a": "high", "b": "low"}, version="1")),
        assessment(IDENTITY, patch=None, review=StaticReview(severities={"a": "low"}, codes=["c"], version="1")),
        assessment(IDENTITY, patch=None, review=StaticReview(error="E", version="1")),
    ]
    summary = summarize(tools)
    assert summary.tools == 5
    assert summary.by_status == {"reviewed": 2, "not_reviewed": 1, "review_failed": 1, "excluded": 1}
    assert summary.by_exclusion == {"it is a CWL tool": 1}
    assert summary.by_disposition == {"refused": 0, "would_refuse": 1, "below_threshold": 2}
    assert (summary.with_codes, summary.with_outstanding_advisories) == (1, 1)
    assert summary.patch_states == {"advisory": 1, "applied": 1}


def test_catalogs_describe_every_rule_and_code() -> None:
    rules = {entry.rule: entry for entry in rule_catalog()}
    assert set(rules) == {str(rule) for rule in Rule}
    assert {rule for rule, entry in rules.items() if entry.kind == "vulnerability"} == set(VULNERABILITY_RULES)
    assert all(entry.description for entry in rules.values())
    assert {entry.code for entry in code_catalog()} == {str(code) for code in Uncheckable}


def test_tool_assessment_schema_is_versioned() -> None:
    # API consumers and reports read ToolAssessment: change its shape, bump ASSESSMENT_FORMAT_VERSION, re-pin.
    schema = json.dumps(ToolAssessment.model_json_schema(), sort_keys=True)
    assert (ASSESSMENT_FORMAT_VERSION, hashlib.md5(schema.encode()).hexdigest()) == (
        1,
        "20874f7d2ac8a2ff463cddb6e5b57665",
    )


def test_without_detail_only_the_outstanding_findings(tmp_path: Path) -> None:
    db = _db(tmp_path, {KEY_FILE: CLEANING})
    result = assess_tool_source(get_tool_source(TOOL), patch_db=db, detail=False)
    assert [s.state for s in result.patches] == ["applied"]
    assert result.status == "reviewed" and "shell-injection" not in result.severities
    assert (result.review, result.patch_review) == (None, None)


def test_an_exclusion_function_reads_the_patched_source(tmp_path: Path) -> None:
    seen = []

    def exclusion(patched: ToolSource) -> str | None:
        seen.append(patched.patch_state)
        return None if patched.patch_state else "unpatched"

    db = _db(tmp_path, {KEY_FILE: CLEANING})
    for detail in (True, False):
        assert (
            assess_tool_source(get_tool_source(TOOL), patch_db=db, exclusion=exclusion, detail=detail).exclusion is None
        )
    assert assess_tool_source(get_tool_source(TOOL), exclusion=exclusion).exclusion == "unpatched"
    # Without detail it is asked before the review, so as not to review a tool it leaves out.
    assert [state is not None for state in seen] == [True, True, True, False]


def test_without_detail_a_tool_left_out_is_not_reviewed(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(tool_source: Any) -> Any:
        raise AssertionError("reviewed a tool the reviews leave out")

    monkeypatch.setattr(assessment_module, "review_tool_source", fail)
    result = assess_tool_source(get_tool_source(TOOL), exclusion="it is a CWL tool", detail=False)
    assert (result.status, result.exclusion, result.review) == ("excluded", "it is a CWL tool", None)


def test_finding_identity_is_finding_match_on_the_model(tmp_path: Path) -> None:
    db = _db(tmp_path, {KEY_FILE: CLEANING})
    reports = [review_tool_source(get_tool_source(path)) for path in [TOOL, *RICHER_TOOLS]]
    reports.append(review_patches(get_tool_source(TOOL), db).after)
    findings = [f for report in reports for f in report.findings]
    assert len(findings) > 3
    for a in findings:
        for b in findings:
            same = finding_identity(FindingModel.of(a)) == finding_identity(FindingModel.of(b))
            assert same == (finding_match(a) == finding_match(b))


def test_finding_models_carry_every_source_ref() -> None:
    report = review_tool_source(get_tool_source(TOOL))
    finding = next(f for f in report.findings if f.rule == "shell-injection")
    model = FindingModel.of(finding)
    assert [(r.accessor, r.param, r.key) for r in model.refs] == [
        (r.accessor, r.param, r.key) for r in sorted_refs(finding.refs)
    ]
    assert model.refs and FindingModel.model_validate_json(model.model_dump_json()) == model


def test_refusable_rules_is_the_refusal_rule() -> None:
    severities = {"shell-injection": "high", "option-injection": "low", "template-exec": "critical"}
    for threshold in ("info", "low", "medium", "high", "critical"):
        expected = StaticReview(severities=severities, version="x").refused_rules(threshold)
        assert refusable_rules(severities, threshold) == sorted(expected)
