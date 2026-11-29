"""Reviewed exclusions: the file format, which findings an entry matches, and how a report shows them."""

import json
import os
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from galaxy.tool_util.parser import get_tool_source
from galaxy.tool_util.security import (
    Report,
    review_tool_source,
)
from galaxy.tool_util.security.__main__ import main
from galaxy.tool_util.security.exclusions import (
    apply_exclusions,
    Exclusions,
    load_exclusions,
    stock_exclusions,
    STOCK_EXCLUSIONS_PATH,
)
from galaxy.tool_util.security.report import CAPABILITY

# One high finding (`$other`, unquoted, keeps `;` but no quote) and one low (`$word`, quoted, can start with a dash).
TOOL = """<tool id="excl_tool" name="Exclusions tool" version="2.0" profile="24.0">
  <command><![CDATA[
python '$__tool_directory__/script.py' '$word' > '$out' &&
echo $other >> '$out'
  ]]></command>
  <inputs>
    <param name="word" type="text"/>
    <param name="other" type="text"><sanitizer><valid initial="string.ascii_letters"><add value=";"/></valid></sanitizer></param>
  </inputs>
  <outputs><data name="out" format="txt"/></outputs>
</tool>
"""

LOW = {"rule": "option-injection", "location": "command", "expr": "$word"}
HIGH = {"rule": "shell-injection", "location": "command", "expr": "$other"}
SIGNED = {"human": "jmchilton", "model": "Opus 5.5 High Effort"}
HUMAN = {"human": "someone"}


def entry(match: dict, **kwds: Any) -> dict:
    return {
        "tool_id": "excl_tool",
        "version": "2.0",
        "match": match,
        "reason": "The script reads its arguments by position.",
        **kwds,
    }


def exclusions(*entries: dict) -> Exclusions:
    return Exclusions.model_validate({"exclusions": list(entries)})


@pytest.fixture
def tool_path(tmp_path) -> str:
    path = tmp_path / "excl_tool.xml"
    path.write_text(TOOL)
    return str(path)


def review(tool_path: str, *entries: dict, **kwds: Any) -> Report:
    report = review_tool_source(get_tool_source(tool_path))
    apply_exclusions(report, [exclusions(*entries)], **kwds)
    return report


def keys(findings) -> list[tuple[str, str]]:
    return [(f.rule, f.expr) for f in findings]


# -- the file format ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("reviewers", [None, []], ids=["no reviewers key", "empty reviewers"])
def test_reviewers_are_optional_and_change_nothing(tool_path, reviewers):
    unreviewed = {key: value for key, value in entry(LOW, reviewers=reviewers).items() if value is not None}
    report = review(tool_path, unreviewed)
    assert [e.finding.expr for e in report.excluded] == ["$word"] and report.excluded[0].reviewers == ()
    assert report.to_dict()["excluded"][0]["exclusion"]["reviewers"] == []


def test_an_entry_with_reviewers_with_and_without_a_model_is_valid():
    parsed = exclusions(entry(LOW, reviewers=[SIGNED, HUMAN]))
    assert [(r.human, r.model) for r in parsed.exclusions[0].reviewers] == [
        ("jmchilton", "Opus 5.5 High Effort"),
        ("someone", None),
    ]
    assert parsed.exclusions[0].match.key == ("option-injection", "command", "$word")


def test_no_entries_is_valid():
    assert exclusions().exclusions == []


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"reason": None}, id="missing reason"),
        pytest.param({"reason": "  "}, id="blank reason"),
        pytest.param({"reviewers": [{"model": "Opus 5.5 High Effort"}]}, id="reviewer without a human"),
        pytest.param({"reviewers": [{}]}, id="empty reviewer"),
        pytest.param({"reviewers": [{"human": " "}]}, id="blank human"),
        pytest.param({"reviewers": [{"human": "jmchilton", "model": ""}]}, id="blank model"),
        pytest.param({"reviewers": [{"human": "jmchilton", "effort": "high"}]}, id="unknown reviewer key"),
        pytest.param({"reviewers": ["jmchilton"]}, id="reviewer not a mapping"),
        pytest.param({"reviewers": {"human": "jmchilton"}}, id="reviewers not a list"),
        pytest.param({"severity": "low"}, id="unknown entry key"),
        pytest.param({"pattern": "FP-E"}, id="no pattern field"),
        pytest.param({"version": 2.0}, id="unquoted version"),
        pytest.param({"version": None}, id="missing version"),
        pytest.param({"tool_id": None}, id="missing tool id"),
        pytest.param({"match": {**LOW, "line": 2}}, id="unknown match key"),
        pytest.param({"match": {"rule": "option-injection", "location": "command"}}, id="match without expr"),
        pytest.param({"match": {**LOW, "expr": ""}}, id="empty expr"),
        pytest.param({"match": {**LOW, "expr": "$word "}}, id="expr with a space around it"),
        pytest.param({"tool_id": " excl_tool"}, id="tool id with a space around it"),
        pytest.param({"version": "2.0\n"}, id="version with a newline"),
    ],
)
def test_invalid_entries_are_refused(change):
    bad = {key: value for key, value in {**entry(LOW), **change}.items() if value is not None}
    with pytest.raises(ValidationError):
        exclusions(bad)


def test_unknown_top_level_key_is_refused():
    with pytest.raises(ValidationError):
        Exclusions.model_validate({"exclusions": [], "reviewed": True})


def test_an_entry_listed_twice_is_refused():
    with pytest.raises(ValidationError, match="listed twice"):
        exclusions(entry(LOW), entry(LOW, reason="Another reason."))


def test_a_file_that_does_not_validate_names_itself(tmp_path):
    path = tmp_path / "bad.yml"
    path.write_text(yaml.safe_dump({"exclusions": [entry(LOW, reason="")]}))
    with pytest.raises(ValueError, match="bad.yml is not a valid exclusions file"):
        load_exclusions(str(path))


def test_the_stock_file_ships_with_the_package_and_is_valid():
    assert os.path.dirname(STOCK_EXCLUSIONS_PATH).endswith(os.path.join("galaxy", "tool_util", "security"))
    assert isinstance(stock_exclusions(), Exclusions)


# -- matching ----------------------------------------------------------------------------------------------


def test_an_exact_match_moves_the_finding_to_excluded(tool_path):
    report = review(tool_path, entry(LOW))
    assert keys(report.findings) == [("shell-injection", "$other")]
    assert keys(e.finding for e in report.excluded) == [("option-injection", "$word")]
    excluded = report.excluded[0]
    assert excluded.reason == "The script reads its arguments by position."
    assert excluded.reviewers == ()


@pytest.mark.parametrize(
    "match",
    [
        pytest.param({**LOW, "rule": "argument-injection"}, id="rule"),
        pytest.param({**LOW, "location": "configfile:script"}, id="location"),
        pytest.param({**LOW, "expr": "${word}"}, id="expr written another way"),
        pytest.param({**LOW, "expr": "$Word"}, id="expr in another case"),
    ],
)
def test_a_near_miss_on_one_field_matches_nothing(tool_path, match):
    report = review(tool_path, entry(match))
    assert len(report.findings) == 2 and report.excluded == []


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"version": "2.0.0"}, id="another version"),
        pytest.param({"version": "2"}, id="a version that compares equal as a number"),
        pytest.param({"tool_id": "excl_tool_2"}, id="another tool id"),
        pytest.param({"tool_id": "Excl_Tool"}, id="another case"),
    ],
)
def test_another_tool_version_matches_nothing(tool_path, change):
    report = review(tool_path, entry(LOW, **change))
    assert len(report.findings) == 2 and report.excluded == []


def test_galaxy_matches_by_the_id_it_gives_the_tool(tool_path):
    # A Tool Shed tool's id in Galaxy is its guid, which no entry naming the bare id matches.
    guid = "toolshed.example.org/repos/owner/repo/excl_tool/2.0"
    assert review(tool_path, entry(LOW), tool_id=guid, version="2.0").excluded == []
    assert len(review(tool_path, entry(LOW, tool_id=guid), tool_id=guid, version="2.0").excluded) == 1


def test_a_tool_without_a_version_gets_galaxy_s_default(tmp_path):
    path = tmp_path / "old.xml"
    path.write_text(TOOL.replace(' version="2.0" profile="24.0"', ""))
    report = review(str(path), entry(LOW, version="1.0.0"))
    assert report.tool_version == "1.0.0"
    assert len(report.excluded) == 1


def test_one_entry_matches_every_finding_with_its_three_fields(tmp_path):
    # Two places of one value, in different contexts, are two findings; the entry matches both.
    path = tmp_path / "twice.xml"
    path.write_text(TOOL.replace("echo $other", "python '$__tool_directory__/other.py' \"$word\""))
    report = review(str(path), entry(LOW))
    matched = [e.finding for e in report.excluded]
    assert [(f.rule, f.expr) for f in matched] == [("option-injection", "$word")] * 2
    assert {f.context for f in matched} == {
        "inside single quotes, in an argument of `python`",
        "inside double quotes, in an argument of `python`",
    }


CLOSING = TOOL.replace("echo $other", "echo '$q'").replace(
    '<param name="word" type="text"/>',
    '<param name="word" type="text"/><param name="q" type="text"><sanitizer sanitize="false"/></param>',
)


def test_a_finding_whose_values_can_close_quotes_is_not_excluded(tmp_path):
    # The quote would flip the quoting of every other value the template writes.
    path = tmp_path / "closing.xml"
    path.write_text(CLOSING)
    report = review(str(path), entry({"rule": "shell-injection", "location": "command", "expr": "$q"}))
    (finding,) = [f for f in report.findings if f.expr == "$q" and f.rule == "shell-injection"]
    assert finding.closes and report.excluded == []


def test_a_capability_finding_is_not_excluded(tmp_path):
    path = tmp_path / "capability.xml"
    path.write_text(TOOL.replace("echo $other", "echo ${__app__.config.root}"))
    report = review_tool_source(get_tool_source(str(path)))
    (capability,) = [f for f in report.findings if f.kind == CAPABILITY and f.expr]
    match = {"rule": capability.rule, "location": capability.location, "expr": capability.expr}
    apply_exclusions(report, [exclusions(entry(match))])
    assert capability in report.findings and report.excluded == []


def test_the_first_file_with_an_entry_for_a_finding_gives_its_reason(tool_path):
    report = review_tool_source(get_tool_source(tool_path))
    first, second = exclusions(entry(LOW, reason="First.")), exclusions(entry(LOW, reason="Second."))
    apply_exclusions(report, [first, second])
    assert [e.reason for e in report.excluded] == ["First."]


def test_applying_twice_changes_nothing(tool_path):
    report = review(tool_path, entry(LOW))
    apply_exclusions(report, [exclusions(entry(LOW))])
    assert len(report.findings) == 1 and len(report.excluded) == 1


def test_what_the_review_found_about_the_template_stays(tool_path):
    plain = review_tool_source(get_tool_source(tool_path))
    report = review(tool_path, entry(LOW), entry(HIGH))
    assert report.findings == []
    assert (report.writes, report.closers, report.reads, report.unchecked_locations, report.rewrites) == (
        plain.writes,
        plain.closers,
        plain.reads,
        plain.unchecked_locations,
        plain.rewrites,
    )


# -- the report --------------------------------------------------------------------------------------------


def test_max_severity_leaves_excluded_findings_out(tool_path):
    assert review(tool_path).max_severity == "high"
    assert review(tool_path, entry(HIGH)).max_severity == "low"
    assert review(tool_path, entry(HIGH), entry(LOW)).max_severity is None


def test_the_report_dict_lists_excluded_findings_with_their_exclusion(tool_path):
    as_dict = review(tool_path, entry(HIGH, reviewers=[SIGNED, HUMAN])).to_dict()
    assert as_dict["tool_version"] == "2.0"
    assert [f["expr"] for f in as_dict["findings"]] == ["$word"]
    (excluded,) = as_dict["excluded"]
    assert (excluded["rule"], excluded["severity"], excluded["expr"], excluded["line"]) == (
        "shell-injection",
        "high",
        "$other",
        3,
    )
    assert excluded["exclusion"] == {
        "reason": "The script reads its arguments by position.",
        "reviewers": [SIGNED, HUMAN],
    }
    json.dumps(as_dict)


# -- the command line --------------------------------------------------------------------------------------


@pytest.fixture
def exclusions_path(tmp_path) -> str:
    path = tmp_path / "exclusions.yml"
    path.write_text(yaml.safe_dump({"exclusions": [entry(LOW)]}))
    return str(path)


def test_cli_lists_excluded_findings_apart(tool_path, exclusions_path, capsys):
    assert main(["--exclusions", exclusions_path, tool_path]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"{tool_path} (excl_tool 2.0)"
    assert lines[1].split()[:2] == ["HIGH", "shell-injection"]
    assert lines[2] == "  excluded: reviewed false positives that no check acts on"
    assert lines[3].split()[:3] == ["LOW", "option-injection", "command:2"]
    assert lines[4].strip() == ("excluded: The script reads its arguments by position.")
    assert len(lines) == 5


def test_cli_names_who_signed_an_entry_off(tool_path, tmp_path, capsys):
    path = tmp_path / "signed.yml"
    path.write_text(yaml.safe_dump({"exclusions": [entry(LOW, reviewers=[SIGNED, HUMAN])]}))
    main(["--exclusions", str(path), tool_path])
    assert capsys.readouterr().out.splitlines()[-1].strip() == (
        "excluded, reviewed by jmchilton (with Opus 5.5 High Effort), someone:"
        " The script reads its arguments by position."
    )


def test_cli_min_severity_applies_to_excluded_findings(tool_path, exclusions_path, capsys):
    main(["--min-severity", "medium", "--exclusions", exclusions_path, tool_path])
    assert "excluded" not in capsys.readouterr().out


def test_cli_without_exclusions_for_the_tool_shows_no_excluded_section(tool_path, capsys):
    main([tool_path])
    assert "excluded" not in capsys.readouterr().out


def test_cli_exclusions_files_add_up(tool_path, exclusions_path, tmp_path, capsys):
    high = tmp_path / "high.yml"
    high.write_text(yaml.safe_dump({"exclusions": [entry(HIGH)]}))
    main(["--json", "--exclusions", exclusions_path, "--exclusions", str(high), tool_path])
    report = json.loads(capsys.readouterr().out)[tool_path]
    assert report["findings"] == [] and report["max_severity"] is None
    assert [f["expr"] for f in report["excluded"]] == ["$other", "$word"]


def test_cli_refuses_an_invalid_exclusions_file(tool_path, tmp_path):
    path = tmp_path / "bad.yml"
    path.write_text(yaml.safe_dump({"exclusions": [entry(LOW, reason="")]}))
    with pytest.raises(ValueError, match="not a valid exclusions file"):
        main(["--exclusions", str(path), tool_path])
