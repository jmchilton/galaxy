"""``galaxy-tool-security-report``: the outstanding findings of the tools a configuration loads."""

import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path

import pytest

from galaxy.app_unittest_utils.toolbox_support import BaseToolBoxTestCase
from galaxy.tool_util.patches import load_tool_patch_database
from galaxy.tool_util.security import (
    assessment as tool_util_assessment,
    patch_review,
)
from galaxy.tool_util.security.assessment import ToolAssessment
from galaxy.tool_util.unittest_utils import functional_test_tool_path
from galaxy.tool_util.unittest_utils.tool_patches import (
    replace_text_op,
    security_patch,
    write_collection,
)
from galaxy.tools import security_report
from galaxy.tools.security_assessment import (
    assess_loaded_tool,
    assess_tool_file,
    iter_loaded_tools,
)
from galaxy.tools.security_refusal import GALAXY_OWN_TOOL
from galaxy.tools.security_report import (
    build_report,
    load_config,
    main,
    REPORT_FORMAT_VERSION,
    ToolboxReport,
)
from galaxy.tools.static_findings import REVIEW_VERSION

IDENTIFIER_TOOL = Path(functional_test_tool_path("identifier_single_unsanitized.xml")).read_text()
ECHO = "echo 'identifier $input1.element_identifier' > 'output1';"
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
    "Jobs whose input identifier held other characters than letters, digits, '_', '-' and '.' now print them as '_'.",
)
CLEAN_TOOL = """<tool id="sec_clean" name="sec_clean" version="1.0">
    <command><![CDATA[echo hello > '$out']]></command>
    <inputs/>
    <outputs><data name="out" format="txt"/></outputs>
</tool>
"""
INTERACTIVE = """<tool id="sec_interactive" name="sec_interactive" version="1.0" tool_type="interactive">
    <entry_points><entry_point name="it"><port>8888</port></entry_point></entry_points>
    <command><![CDATA[echo '$text' > '$out']]></command>
    <inputs><param name="text" type="text"><sanitizer sanitize="false"/></param></inputs>
    <outputs><data name="out" format="txt"/></outputs>
</tool>
"""
INTERACTIVE_TOOL = "it is an interactive tool"
DISCOVER_TOOLS = security_report.discover_tools
TOOL_IDS = ("sec_unsafe", "sec_cleaned", "sec_clean", "sec_interactive")
COMPARED = ("status", "exclusion", "severities", "dispositions", "refused_rules", "codes", "patches")


def _write_tools(directory: Path) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    for tool_id in ("sec_unsafe", "sec_cleaned"):
        (directory / f"{tool_id}.xml").write_text(
            IDENTIFIER_TOOL.replace(
                'id="identifier_single_unsanitized" name="identifier_single_unsanitized"',
                f'id="{tool_id}" name="{tool_id}"',
            )
        )
    (directory / "sec_clean.xml").write_text(CLEAN_TOOL)
    (directory / "sec_interactive.xml").write_text(INTERACTIVE)
    conf = directory / "tool_conf.xml"
    items = "".join(f'<tool file="{tool_id}.xml"/>' for tool_id in TOOL_IDS)
    conf.write_text(f'<toolbox tool_path="{directory}"><section id="sec" name="Security">{items}</section></toolbox>')
    collection = write_collection(directory / "patches", {"_local/sec_cleaned/1.0.0.yml": CLEANING})
    return conf, collection


def _galaxy_yml(tmp_path: Path, conf: Path, collection: Path | None, **options: object) -> Path:
    lines = [
        "galaxy:",
        f"  data_dir: {tmp_path / 'data'}",
        f"  tool_config_file: {conf}",
        "  interactivetools_enable: true",
    ]
    if collection is not None:
        lines.append(f"  tool_patch_paths: [{collection}]")
    lines += [f"  {key}: {json.dumps(value)}" for key, value in options.items()]
    path = tmp_path / "galaxy.yml"
    path.write_text("\n".join(lines) + "\n")
    return path


@pytest.fixture(autouse=True)
def without_bundled_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    """Leave out the bundled tools (about 170, each reviewed) unless a test asks for them."""
    monkeypatch.setattr(
        security_report,
        "discover_tools",
        lambda config, **kwargs: DISCOVER_TOOLS(config, **{**kwargs, "include_bundled": False}),
    )
    # Loading the Galaxy config points tempfile.tempdir into its data_dir.
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)


@pytest.fixture
def galaxy_yml(tmp_path: Path) -> Path:
    conf, collection = _write_tools(tmp_path / "tools")
    return _galaxy_yml(tmp_path, conf, collection)


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, dict]:
    code = main(argv)
    return code, json.loads(capsys.readouterr().out)


def _by_id(document: dict) -> dict[str, dict]:
    return {tool["tool_id"]: tool for tool in document["tools"]}


def test_report_lists_the_outstanding_tools(galaxy_yml: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, document = _run(["-c", str(galaxy_yml)], capsys)
    assert code == 0
    assert (document["format"], document["format_version"]) == ("galaxy-tool-security-toolbox-report", 1)
    assert document["assessment_format_version"] == tool_util_assessment.ASSESSMENT_FORMAT_VERSION
    assert document["review_version"] == REVIEW_VERSION
    assert document["config"]["mode"] == "off"
    assert document["config"]["severity"] == "high"
    assert [c["name"] for c in document["config"]["tool_patches"]["collections"]] == ["test-patches"]
    tools = _by_id(document)
    # The cleaned and clean tools have nothing outstanding; excluded tools are left out of the list.
    assert "sec_unsafe" in tools and not {"sec_cleaned", "sec_clean", "sec_interactive"} & set(tools)
    unsafe = tools["sec_unsafe"]
    assert unsafe["status"] == "reviewed"
    assert unsafe["dispositions"]["shell-injection"] == "would_refuse"
    assert (unsafe["panel_section_id"], unsafe["panel_section_name"]) == ("sec", "Security")
    assert unsafe["review"] is None
    summary = document["summary"]
    assert summary["tools"] >= len(TOOL_IDS)
    assert summary["by_exclusion"][INTERACTIVE_TOOL] == 1
    # Galaxy's own hidden tools are found and left out.
    assert summary["by_exclusion"][GALAXY_OWN_TOOL] >= 1
    assert summary["patch_states"] == {"applied": 1}
    assert summary["by_disposition"]["would_refuse"] >= 1


def test_include_clean_and_excluded(galaxy_yml: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, document = _run(["-c", str(galaxy_yml), "--include-clean", "--include-excluded"], capsys)
    tools = _by_id(document)
    assert set(TOOL_IDS) <= set(tools)
    cleaned = tools["sec_cleaned"]
    assert cleaned["status"] == "reviewed" and "shell-injection" not in cleaned["severities"]
    assert [state["state"] for state in cleaned["patches"]] == ["applied"]
    interactive = tools["sec_interactive"]
    assert (interactive["status"], interactive["exclusion"]) == ("excluded", INTERACTIVE_TOOL)
    # Listed with its findings, which are not outstanding.
    assert "shell-injection" in {f["rule"] for f in interactive["review"]["findings"]}
    assert interactive["severities"] == {} and interactive["dispositions"] == {}
    assert any(t["exclusion"] == GALAXY_OWN_TOOL for t in document["tools"])


def test_excluded_tools_are_not_reviewed_unless_listed(galaxy_yml: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reviewed = []
    original = tool_util_assessment.review_tool_source

    def spy(tool_source):
        reviewed.append(tool_source.parse_id())
        return original(tool_source)

    monkeypatch.setattr(tool_util_assessment, "review_tool_source", spy)
    monkeypatch.setattr(patch_review, "review_tool_source", spy)
    config = load_config(str(galaxy_yml))
    build_report(config)
    assert "sec_interactive" not in reviewed and "sec_unsafe" in reviewed
    reviewed.clear()
    build_report(config, include_excluded=True)
    assert "sec_interactive" in reviewed


def test_detail_adds_the_reviews(galaxy_yml: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, document = _run(["-c", str(galaxy_yml), "--detail", "--include-clean"], capsys)
    tools = _by_id(document)
    cleaned = tools["sec_cleaned"]
    assert "shell-injection" in {f["rule"] for f in cleaned["patch_review"]["cleared"]}
    assert tools["sec_unsafe"]["review"]["findings"]
    assert tools["sec_unsafe"]["patch_review"] is None


def test_an_open_advisory_on_an_applied_patch_is_outstanding(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    conf, collection = _write_tools(tmp_path / "tools")
    advisory = {"fixed_in": "1.0.1", "vulnerable": True, "action": "upgrade", "code": "partial_fix", "reason": "r"}
    write_collection(collection, {"_local/sec_cleaned/1.0.0.yml": {**CLEANING, "advisory": advisory}})
    yml = _galaxy_yml(tmp_path, conf, collection)
    code, document = _run(["-c", str(yml), "--tool-id", "sec_cleaned", "--fail-on", "advisory"], capsys)
    # The patch cleans the tool, but its advisory says the hole is not all fixed.
    assert code == 1
    cleaned = _by_id(document)["sec_cleaned"]
    assert cleaned["severities"] == {}
    assert [(s["state"], s["advisory"]["code"]) for s in cleaned["advisories_outstanding"]] == [
        ("applied", "partial_fix")
    ]
    assert document["summary"]["with_outstanding_advisories"] == 1


@pytest.mark.parametrize(
    "pattern, states, outstanding",
    [
        # The checks pass on the unpatched tool: it was fixed some other way.
        ("no_such_text", [("mismatch", "passed")], []),
        ("element_identifier", [("mismatch", "failed"), ("exposed", "failed")], ["mismatch", "exposed"]),
    ],
    ids=["checks_pass", "checks_fail"],
)
def test_a_mismatch_is_outstanding_unless_its_checks_pass(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    pattern: str,
    states: list[tuple[str, str]],
    outstanding: list[str],
) -> None:
    conf, collection = _write_tools(tmp_path / "tools")
    check = {"absent": {"path": "command", "pattern": pattern, "reason": "The identifier reaches the command."}}
    mismatching = {**CLEANING, "ops": [replace_text_op("command", "no such text", "echo")], "checks": [check]}
    write_collection(collection, {"_local/sec_cleaned/1.0.0.yml": mismatching})
    yml = _galaxy_yml(tmp_path, conf, collection)
    code, document = _run(["-c", str(yml), "--tool-id", "sec_cleaned", "--fail-on", "advisory"], capsys)
    cleaned = _by_id(document)["sec_cleaned"]
    assert [(s["state"], s["checks"]) for s in cleaned["patches"]] == states
    assert [s["state"] for s in cleaned["advisories_outstanding"]] == outstanding
    assert document["summary"]["with_outstanding_advisories"] == int(bool(outstanding))
    assert code == int(bool(outstanding))


@pytest.mark.parametrize(
    "fail_on, exit_code",
    [("critical", 0), ("high", 1), ("info", 1), ("advisory", 0)],
)
def test_fail_on(galaxy_yml: Path, capsys: pytest.CaptureFixture[str], fail_on: str, exit_code: int) -> None:
    assert main(["-c", str(galaxy_yml), "--fail-on", fail_on, "--tool-id", "sec_*"]) == exit_code


def test_fail_on_ignores_excluded_tools(galaxy_yml: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, document = _run(["-c", str(galaxy_yml), "--fail-on", "high", "--tool-id", "sec_interactive"], capsys)
    assert code == 0 and document["summary"]["tools"] == 1


def test_severity_sets_the_dispositions(galaxy_yml: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, document = _run(["-c", str(galaxy_yml), "--severity", "critical", "--tool-id", "sec_unsafe"], capsys)
    assert document["config"]["severity"] == "critical"
    assert _by_id(document)["sec_unsafe"]["dispositions"]["shell-injection"] == "below_threshold"


def test_tool_id_patterns(galaxy_yml: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, document = _run(["-c", str(galaxy_yml), "--include-clean", "--tool-id", "sec_clean*"], capsys)
    assert sorted(_by_id(document)) == ["sec_clean", "sec_cleaned"]
    assert document["summary"]["tools"] == 2


def test_refusal_mode_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    conf, collection = _write_tools(tmp_path / "tools")
    yml = _galaxy_yml(tmp_path, conf, collection, tool_security_refuse_static_findings=True)
    _, document = _run(["-c", str(yml), "--tool-id", "sec_unsafe"], capsys)
    assert (document["config"]["mode"], document["config"]["refusing"], document["config"]["reporting"]) == (
        "refusing",
        True,
        True,
    )
    unsafe = _by_id(document)["sec_unsafe"]
    assert (unsafe["dispositions"]["shell-injection"], unsafe["refused_rules"]) == ("refused", ["shell-injection"])


def test_tool_patch_path_replaces_the_configured_collections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    conf, collection = _write_tools(tmp_path / "tools")
    yml = _galaxy_yml(tmp_path, conf, None)
    _, unpatched = _run(["-c", str(yml), "--tool-id", "sec_cleaned"], capsys)
    assert unpatched["config"]["tool_patches"] is None
    assert "shell-injection" in _by_id(unpatched)["sec_cleaned"]["severities"]
    _, patched = _run(["-c", str(yml), "--tool-id", "sec_cleaned", "--tool-patch-path", str(collection)], capsys)
    assert patched["tools"] == []


def test_relative_tool_patch_path_resolves_against_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    conf, collection = _write_tools(tmp_path / "tools")
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    yml = _galaxy_yml(config_dir, conf, None)
    # The collection is only under the working directory, not under config_dir.
    monkeypatch.chdir(collection.parent)
    _, patched = _run(["-c", str(yml), "--tool-id", "sec_cleaned", "--tool-patch-path", collection.name], capsys)
    assert patched["config"]["tool_patches"] is not None
    assert patched["tools"] == []


def test_unparsable_tools_are_errors(galaxy_yml: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (galaxy_yml.parent / "tools" / "sec_clean.xml").write_text("<tool")
    code, document = _run(["-c", str(galaxy_yml), "--tool-id", "sec_*"], capsys)
    assert code == 0
    assert [os.path.basename(e["path"]) for e in document["errors"]] == ["sec_clean.xml"]


def test_output_file_is_private(galaxy_yml: Path, tmp_path: Path) -> None:
    output = tmp_path / "report.json"
    output.write_text("old")
    output.chmod(0o644)
    assert main(["-c", str(galaxy_yml), "-o", str(output), "--tool-id", "sec_unsafe"]) == 0
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert json.loads(output.read_text())["tools"][0]["tool_id"] == "sec_unsafe"


def test_parallel_workers_give_the_same_report(galaxy_yml: Path) -> None:
    config = load_config(str(galaxy_yml))
    serial = build_report(config, include_clean=True, include_excluded=True)
    parallel = build_report(config, include_clean=True, include_excluded=True, parallel=2, config_file=str(galaxy_yml))
    assert parallel.tools == serial.tools
    assert parallel.summary == serial.summary


def test_shed_tools_are_known_by_their_guid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    tools = tmp_path / "shed_tools" / "toolshed.example.org" / "repos" / "owner" / "repo" / "abcdef012345" / "repo"
    tools.mkdir(parents=True)
    (tools / "unsafe.xml").write_text(IDENTIFIER_TOOL.replace('id="identifier_single_unsanitized"', 'id="sec_shed"'))
    guid = "toolshed.example.org/repos/owner/repo/sec_shed/1.0.0"
    shed_conf = tmp_path / "shed_tool_conf.xml"
    shed_conf.write_text(f"""<toolbox tool_path="{tmp_path / 'shed_tools'}">
<tool file="toolshed.example.org/repos/owner/repo/abcdef012345/repo/unsafe.xml" guid="{guid}">
  <tool_shed>toolshed.example.org</tool_shed><repository_name>repo</repository_name>
  <repository_owner>owner</repository_owner><installed_changeset_revision>abcdef012345</installed_changeset_revision>
  <id>{guid}</id><version>1.0.0</version>
</tool></toolbox>""")
    yml = _galaxy_yml(tmp_path, shed_conf, None)
    _, document = _run(["-c", str(yml), "--tool-id", "*sec_shed*"], capsys)
    (tool,) = document["tools"]
    assert (tool["tool_id"], tool["guid"]) == (guid, guid)
    assert tool["tool_shed_repository"] == {
        "tool_shed": "toolshed.example.org",
        "owner": "owner",
        "name": "repo",
        "changeset_revision": "abcdef012345",
    }


class TestReportMatchesTheLoadedToolbox(BaseToolBoxTestCase):
    def test_report_matches_the_loaded_tools(self):
        directory = Path(self.test_directory) / "sec_tools"
        conf, collection = _write_tools(directory)
        self.app.config.tool_security_refuse_static_findings = True
        self.app.config.interactivetools_enable = True
        self.app.tool_patches = load_tool_patch_database([str(collection)])
        self.config_files.append(str(conf))
        loaded = {
            tool.id: assess_loaded_tool(self.toolbox, tool, self.app.config)
            for tool in iter_loaded_tools(self.toolbox)
            if tool.id in TOOL_IDS
        }
        assert set(loaded) == set(TOOL_IDS)
        saved = tempfile.tempdir
        try:
            yml = _galaxy_yml(directory, conf, collection, tool_security_refuse_static_findings=True)
            config = load_config(str(yml))
        finally:
            tempfile.tempdir = saved
        report = build_report(config, include_clean=True, include_excluded=True, tool_ids=["sec_*"])
        reported: dict[str, ToolAssessment] = {a.tool_id: a for a in report.tools}
        assert set(reported) == set(TOOL_IDS)
        for tool_id in TOOL_IDS:
            for field in COMPARED:
                assert getattr(reported[tool_id], field) == getattr(loaded[tool_id], field), (tool_id, field)
            # And the report is assess_tool_file of each file, whose detail matches the loaded tool (phase 1).
            from_file = assess_tool_file(config, self.app.tool_patches, loaded[tool_id].config_file)
            assert reported[tool_id].severities == from_file.severities


def test_bundled_and_hidden_tools_are_found(galaxy_yml: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(security_report, "discover_tools", DISCOVER_TOOLS)
    confs = {tool.tool_conf for tool in security_report.discovered_tools(load_config(str(galaxy_yml)))}
    assert {"<bundled>", "<hidden-lib>"} <= confs


def test_report_json_is_versioned() -> None:
    # Admins' scripts read the report: change its shape, bump REPORT_FORMAT_VERSION, re-pin.
    schema = json.dumps(ToolboxReport.model_json_schema(), sort_keys=True)
    assert (REPORT_FORMAT_VERSION, hashlib.md5(schema.encode()).hexdigest()) == (
        1,
        "ed9b57b165f3b370d9e6610e38322f6d",
    )


def test_fail_on_uncheckable_and_error(galaxy_yml: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    def raises(tool_source):
        raise ValueError("boom")

    original = tool_util_assessment.review_tool_source
    monkeypatch.setattr(tool_util_assessment, "review_tool_source", raises)
    monkeypatch.setattr(patch_review, "review_tool_source", raises)
    code, document = _run(["-c", str(galaxy_yml), "--tool-id", "sec_unsafe", "--fail-on", "uncheckable"], capsys)
    assert code == 1 and _by_id(document)["sec_unsafe"]["status"] == "review_failed"
    monkeypatch.setattr(tool_util_assessment, "review_tool_source", original)
    monkeypatch.setattr(patch_review, "review_tool_source", original)
    (galaxy_yml.parent / "tools" / "sec_clean.xml").write_text("<tool")
    assert main(["-c", str(galaxy_yml), "--tool-id", "sec_*"]) == 0
    assert main(["-c", str(galaxy_yml), "--tool-id", "sec_*", "--fail-on", "error"]) == 1


def test_offline_exclusions_name_what_galaxy_leaves_out() -> None:
    from galaxy.tool_util.security.assessment import DECLARED_EXCLUSIONS
    from galaxy.tools.security_refusal import _EXCLUDED_TOOL_TYPES

    assert DECLARED_EXCLUSIONS["interactive"] == _EXCLUDED_TOOL_TYPES["interactive"]
