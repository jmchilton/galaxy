"""Scans of directories of tools, their summaries, and diffs between two scans (``galaxy-tool-security-diff``)."""

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from galaxy.tool_util.security.__main__ import (
    main as review_main,
    SUMMARY_KEY,
)
from galaxy.tool_util.security.assessment import (
    FindingModel,
    ReviewModel,
    SourceRefModel,
    ToolAssessment,
)
from galaxy.tool_util.security.diff import main as diff_main
from galaxy.tool_util.security.directory import (
    DIFF_FORMAT_VERSION,
    diff_scans,
    gate_failures,
    load_scan,
    MACROS_OUTSIDE,
    offline_patch_database,
    parse_git_side,
    SCAN_FORMAT_VERSION,
    scan_git_revision,
    scan_paths,
    ScanDiff,
    ScanDocument,
    ScannedTool,
    ScanSummary,
    summarize,
)
from galaxy.tool_util.security.spec import tool_path
from galaxy.tool_util.unittest_utils.tool_patches import (
    replace_text_op,
    security_patch,
    write_collection,
)

STRAY_QUOTE = tool_path("stray_quote.xml")
PIPE = tool_path("pipe_to_shell.xml")
TOOL = """<tool id="{id}" name="{id}" version="{version}">
    <command><![CDATA[{command}]]></command>
    <inputs>
        <param name="text" type="text"><sanitizer sanitize="false"/></param>
        <param name="word" type="text"/>
    </inputs>
    <outputs><data name="out" format="txt"/></outputs>
</tool>
"""
UNSAFE = "echo '$text' > '$out'"
FIXED = "echo '$word' > '$out'"
MOVED = "echo start > '$out' &&\necho '$text' >> '$out'"

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _write(directory: Path, name: str, command: str, tool_id: str = "t", version: str = "1.0") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(TOOL.format(id=tool_id, version=version, command=command))
    return path


def _finding(severity: str = "high", line: int = 1, param: str = "text", rule: str = "shell-injection"):
    return FindingModel(
        rule=rule,
        kind="vulnerability",
        severity=severity,
        message=f"{param} message",
        line=line,
        context="single-quoted",
        params=[param],
        refs=[SourceRefModel(accessor="value", param=param)],
    )


def _tool(tool_id: str, findings: list[FindingModel], version: str = "1.0", path: str = "", codes=()) -> ScannedTool:
    return ScannedTool(
        path=path or f"{tool_id}.xml",
        assessment=ToolAssessment(
            tool_id=tool_id,
            version=version,
            status="reviewed",
            review=ReviewModel(findings=findings),
            codes=list(codes),
            max_severity=max((f.severity for f in findings), default=None),
        ),
    )


def _scan(*tools: ScannedTool) -> ScanDocument:
    return ScanDocument(tools=list(tools))


# --- scans and summaries ---


def test_scan_assesses_each_tool_with_its_review(tmp_path: Path) -> None:
    _write(tmp_path / "tools", "unsafe.xml", UNSAFE)
    _write(tmp_path / "tools" / "nested", "fixed.xml", FIXED, tool_id="f")
    (tmp_path / "tools" / "broken.xml").write_text('<tool id="broken" name="b" version="1"><command>')
    scan = scan_paths([str(tmp_path / "tools")])
    assert (scan.format, scan.format_version) == ("galaxy-tool-security-scan", 1)
    tools = {t.path: t.assessment for t in scan.tools}
    assert sorted(tools) == ["nested/fixed.xml", "unsafe.xml"]
    assert tools["unsafe.xml"].severities["shell-injection"] == "high"
    assert tools["unsafe.xml"].dispositions["shell-injection"] == "would_refuse"
    assert tools["unsafe.xml"].review is not None
    assert "shell-injection" not in tools["nested/fixed.xml"].severities
    assert [e.path for e in scan.errors] == ["broken.xml"]
    assert ScanDocument.model_validate_json(scan.model_dump_json()) == scan


def test_scan_with_tool_patches_keeps_the_review_before_them(tmp_path: Path) -> None:
    _write(tmp_path / "tools", "unsafe.xml", UNSAFE)
    patch = security_patch([replace_text_op("command", "'$text'", "'$word'")], "unusual_inputs", "No text.")
    collection = write_collection(tmp_path / "c", {"_local/t/1.0.yml": patch})
    scan = scan_paths([str(tmp_path / "tools")], patch_db=offline_patch_database([str(collection)]))
    (tool,) = scan.tools
    assert [s.state for s in tool.assessment.patches] == ["applied"]
    assert "shell-injection" not in tool.assessment.severities
    assert tool.assessment.patch_review is not None
    assert "shell-injection" in {f.rule for f in tool.assessment.patch_review.cleared}


def test_summary_counts_findings_codes_and_the_worst_tools() -> None:
    scan = scan_paths([STRAY_QUOTE, PIPE])
    summary = summarize(scan)
    findings = [f for t in scan.tools for f in (t.assessment.review.findings if t.assessment.review else [])]
    assert summary.tools == 2 and summary.errors == 0
    assert sum(summary.by_severity.values()) == len(findings)
    assert sum(sum(c.values()) for c in summary.by_rule.values()) == len(findings)
    assert summary.by_rule["shell-injection"]["high"] >= 2
    assert summary.by_code == {"uncheckable-letters-are-code": 1}
    assert summary.worst[0].path in ("stray_quote.xml", "pipe_to_shell.xml")
    assert summary.worst[0].max_severity == max(
        (w.max_severity for w in summary.worst), key=["low", "medium", "high", "critical"].index
    )
    assert summary.assessments.by_status["reviewed"] == 2


def test_summary_names_at_most_the_worst_tools() -> None:
    scan = _scan(*[_tool(f"t{i}", [_finding("low")] * i) for i in range(1, 4)], _tool("crit", [_finding("critical")]))
    assert [w.tool_id for w in summarize(scan, worst=2).worst] == ["crit", "t3"]


def test_review_cli_summary_text_and_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert review_main(["--summary", STRAY_QUOTE]) == 0
    out = capsys.readouterr().out
    assert "findings by rule:" in out and "worst tools:" in out
    review_main(["--json", STRAY_QUOTE])
    plain = json.loads(capsys.readouterr().out)
    review_main(["--json", "--summary", STRAY_QUOTE])
    with_summary = json.loads(capsys.readouterr().out)
    summary = with_summary.pop(SUMMARY_KEY)
    assert with_summary == plain
    assert summary["tools"] == 1 and summary["by_rule"]["shell-injection"]


# --- diffs of scans ---


def test_a_finding_that_moved_is_unchanged() -> None:
    diff = diff_scans(_scan(_tool("t", [_finding(line=1)])), _scan(_tool("t", [_finding(line=9)])))
    assert diff.tools == [] and diff.totals.introduced == diff.totals.cleared == 0


def test_a_lowered_finding_is_changed_not_cleared() -> None:
    diff = diff_scans(_scan(_tool("t", [_finding("high")])), _scan(_tool("t", [_finding("low")])))
    (tool,) = diff.tools
    assert (tool.status, tool.cleared, tool.introduced) == ("changed", [], [])
    assert [(c.before.severity, c.after.severity) for c in tool.changed] == [("high", "low")]


def test_reading_another_input_is_cleared_and_introduced() -> None:
    diff = diff_scans(_scan(_tool("t", [_finding(param="a")])), _scan(_tool("t", [_finding(param="b")])))
    (tool,) = diff.tools
    assert [f.params for f in tool.cleared] == [["a"]] and [f.params for f in tool.introduced] == [["b"]]


def test_reading_the_same_input_another_way_is_another_finding() -> None:
    other = _finding()
    other.refs = [SourceRefModel(accessor="element_identifier", param="text")]
    (tool,) = diff_scans(_scan(_tool("t", [_finding()])), _scan(_tool("t", [other]))).tools
    assert len(tool.cleared) == len(tool.introduced) == 1


def test_tools_added_removed_and_codes() -> None:
    before = _scan(_tool("gone", [_finding()]), _tool("kept", [], codes=["uncheckable-a"]))
    after = _scan(_tool("new", [_finding()]), _tool("kept", [], codes=["uncheckable-b"]))
    diff = diff_scans(before, after)
    assert {(t.tool_id, t.status) for t in diff.tools} == {("gone", "removed"), ("new", "added"), ("kept", "changed")}
    kept = next(t for t in diff.tools if t.tool_id == "kept")
    assert (kept.codes_added, kept.codes_removed) == (["uncheckable-b"], ["uncheckable-a"])
    assert (diff.totals.tools_added, diff.totals.tools_removed, diff.totals.introduced, diff.totals.cleared) == (
        1,
        1,
        1,
        1,
    )


def test_versions_are_different_tools() -> None:
    diff = diff_scans(_scan(_tool("t", [_finding()], version="1.0")), _scan(_tool("t", [_finding()], version="2.0")))
    assert {(t.version, t.status) for t in diff.tools} == {("1.0", "removed"), ("2.0", "added")}


def test_a_repeated_id_and_version_is_told_apart_by_path() -> None:
    before = _scan(_tool("t", [_finding()], path="a/t.xml"), _tool("t", [], path="b/t.xml"))
    after = _scan(_tool("t", [], path="a/t.xml"), _tool("t", [], path="b/t.xml"))
    (tool,) = diff_scans(before, after).tools
    assert (tool.before_path, tool.after_path, len(tool.cleared)) == ("a/t.xml", "a/t.xml", 1)


def test_a_tool_repeated_on_one_side_only_matches_its_path() -> None:
    before = _scan(_tool("t", [_finding()], path="a/t.xml"))
    after = _scan(_tool("t", [_finding()], path="a/t.xml"), _tool("t", [], path="b/t.xml"))
    (tool,) = diff_scans(before, after).tools
    assert (tool.status, tool.after_path) == ("added", "b/t.xml")


def test_rule_and_tool_id_filters() -> None:
    before = _scan(_tool("t", [_finding(rule="shell-injection")]), _tool("u", [_finding()]))
    after = _scan(_tool("t", [_finding(rule="option-injection", severity="low")]), _tool("u", []))
    assert [t.tool_id for t in diff_scans(before, after, tool_ids=["t*"]).tools] == ["t"]
    (tool,) = diff_scans(before, after, rules=["option-injection"], tool_ids=["t"]).tools
    assert ([f.rule for f in tool.introduced], tool.cleared) == (["option-injection"], [])


# --- the diff command line ---


def test_diff_of_two_directories(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(tmp_path / "before", "t.xml", UNSAFE)
    _write(tmp_path / "after", "t.xml", MOVED)
    assert diff_main([str(tmp_path / "before"), str(tmp_path / "after"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["tools"] == []
    _write(tmp_path / "fixed", "t.xml", FIXED)
    assert diff_main([str(tmp_path / "after"), str(tmp_path / "fixed")]) == 0
    out = capsys.readouterr().out
    assert "CLEARED  HIGH     shell-injection" in out
    assert diff_main([str(tmp_path / "fixed"), str(tmp_path / "before"), "--fail-on-introduced"]) == 1
    assert "NEW      HIGH     shell-injection" in capsys.readouterr().out
    assert diff_main([str(tmp_path / "fixed"), str(tmp_path / "before"), "--fail-on-introduced", "critical"]) == 0


def test_diff_reads_saved_scans_and_review_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(tmp_path / "before", "t.xml", UNSAFE)
    _write(tmp_path / "after", "t.xml", FIXED)
    review_main(["--json", str(tmp_path / "before")])
    review_json = tmp_path / "review.json"
    review_json.write_text(capsys.readouterr().out)
    scan_json = tmp_path / "scan.json"
    scan_json.write_text(scan_paths([str(tmp_path / "before")]).model_dump_json())
    from_review = load_scan(str(review_json))
    assert from_review.tools[0].assessment.severities == load_scan(str(scan_json)).tools[0].assessment.severities
    for saved in (review_json, scan_json):
        assert diff_main([str(saved), str(tmp_path / "after"), "--json"]) == 0
        (tool,) = json.loads(capsys.readouterr().out)["tools"]
        assert "shell-injection" in {f["rule"] for f in tool["cleared"]}
        assert "shell-injection" not in {f["rule"] for f in tool["introduced"]}


def test_diff_applies_tool_patches_on_both_sides(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(tmp_path / "before", "t.xml", UNSAFE)
    _write(tmp_path / "after", "t.xml", UNSAFE, version="1.1")
    patch = security_patch([replace_text_op("command", "'$text'", "'$word'")], "unusual_inputs", "No text.")
    collection = write_collection(tmp_path / "c", {"_local/t/1.0.yml": patch})
    diff_main([str(tmp_path / "before"), str(tmp_path / "after"), "--json", "--tool-patch-path", str(collection)])
    tools = {t["version"]: t for t in json.loads(capsys.readouterr().out)["tools"]}
    # 1.0 is patched clean of it; 1.1 has no patch file.
    assert tools["1.0"]["status"] == "removed"
    assert "shell-injection" not in {f["rule"] for f in tools["1.0"]["cleared"]}
    assert "shell-injection" in {f["rule"] for f in tools["1.1"]["introduced"]}


def test_diff_rejects_a_missing_collection(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        diff_main([str(tmp_path), str(tmp_path), "--tool-patch-path", str(tmp_path / "missing")])
    assert raised.value.code == 2


# --- git revisions ---


def _git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.org",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.org",
    }
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env, text=True).stdout


def _git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _write(repo / "tools" / "t", "t.xml", UNSAFE)
    (repo / "tools" / "t" / "test-data").mkdir()
    (repo / "tools" / "t" / "test-data" / "big.txt").write_text("data")
    _write(repo / "other", "o.xml", UNSAFE, tool_id="o")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "unsafe")
    _write(repo / "tools" / "t", "t.xml", FIXED)
    _git(repo, "commit", "-q", "-am", "fixed")
    return repo


def test_parse_git_side() -> None:
    assert parse_git_side("git:/r@HEAD~1:tools/t") == ("/r", "HEAD~1", "tools/t")
    assert parse_git_side("git:../r@abc") == ("../r", "abc", None)
    with pytest.raises(ValueError):
        parse_git_side("git:/r")


@needs_git
def test_scan_of_a_git_revision(tmp_path: Path) -> None:
    repo = _git_repo(tmp_path)
    scan = scan_git_revision(str(repo), "HEAD~1", "tools")
    assert [t.path for t in scan.tools] == ["t/t.xml"]
    assert scan.tools[0].assessment.severities["shell-injection"] == "high"
    head = _git(repo, "rev-parse", "HEAD~1").strip()
    assert scan.source == f"git:{repo}@{head}:tools"
    assert scan_git_revision(str(repo), "HEAD", "tools").tools[0].assessment.severities.get("shell-injection") is None


@needs_git
def test_diff_of_two_git_revisions(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _git_repo(tmp_path)
    assert diff_main([f"git:{repo}@HEAD~1:tools", f"git:{repo}@HEAD:tools", "--json"]) == 0
    (tool,) = json.loads(capsys.readouterr().out)["tools"]
    assert tool["tool_id"] == "t" and "shell-injection" in {f["rule"] for f in tool["cleared"]}


@needs_git
def test_a_bad_git_revision_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _git_repo(tmp_path)
    assert diff_main([f"git:{repo}@nope", str(tmp_path)]) == 2
    assert "VcsError" in capsys.readouterr().err


@pytest.mark.parametrize(
    "model, version, digest",
    [
        (ScanDocument, SCAN_FORMAT_VERSION, "f2bdfef89733ed03aa59b4f9cb5450e6"),
        (ScanSummary, SCAN_FORMAT_VERSION, "197e4df63161fca7a7ca61bb367cf3a3"),
        (ScanDiff, DIFF_FORMAT_VERSION, "fe9c3508e2ff7b40c80f01b4ee7aaed7"),
    ],
)
def test_json_formats_are_versioned(model, version, digest) -> None:
    # Saved scans and diffs are read back: change a model's shape, bump its format version, re-pin.
    schema = json.dumps(model.model_json_schema(), sort_keys=True)
    assert (version, hashlib.md5(schema.encode()).hexdigest()) == (1, digest)


# --- after the phase 2 review ---


@needs_git
def test_git_sides_drop_symlinks_that_leave_the_repository(tmp_path: Path, capsys) -> None:
    repo = _git_repo(tmp_path)
    secret = tmp_path / "secret.xml"
    secret.write_text("<macros/>")
    (repo / "tools" / "t" / "absolute.xml").symlink_to(secret)
    (repo / "tools" / "t" / "relative.xml").symlink_to("../../../secret.xml")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "links")
    scan = scan_git_revision(str(repo), "HEAD", "tools")
    assert [t.path for t in scan.tools] == ["t/t.xml"] and scan.errors == []
    assert diff_main([f"git:{repo}@HEAD~1:tools", f"git:{repo}@HEAD:tools", "--json"]) == 0


@needs_git
def test_git_sides_copy_macros_linked_from_elsewhere_in_the_repository(tmp_path: Path, capsys) -> None:
    repo = _git_repo(tmp_path)
    shared = repo / "shared"
    shared.mkdir()
    (shared / "macros.xml").write_text(
        "<macros><xml name=\"cmd\"><command><![CDATA[echo '$text' > '$out']]></command></xml></macros>"
    )
    tool = repo / "tools" / "m"
    tool.mkdir()
    (tool / "macros.xml").symlink_to("../../shared/macros.xml")
    (tool / "m.xml").write_text(
        TOOL.format(id="m", version="1.0", command="x").replace(
            "<command><![CDATA[x]]></command>", '<macros><import>macros.xml</import></macros><expand macro="cmd"/>'
        )
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "macros")
    scan = scan_git_revision(str(repo), "HEAD", "tools")
    assert scan.errors == []
    tools = {t.path: t.assessment for t in scan.tools}
    assert tools["m/m.xml"].severities["shell-injection"] == "high"


def test_tools_importing_macros_from_outside_an_archived_tree_are_errors(tmp_path: Path) -> None:
    (tmp_path / "outside.xml").write_text('<macros><token name="@X@">x</token></macros>')
    tree = tmp_path / "tree"
    _write(tree, "t.xml", UNSAFE)
    (tree / "t.xml").write_text(
        (tree / "t.xml").read_text().replace("<inputs>", "<macros><import>../outside.xml</import></macros><inputs>")
    )
    assert scan_paths([str(tree)]).tools
    contained = scan_paths([str(tree)], contain=str(tree))
    assert contained.tools == [] and [e.error for e in contained.errors] == [MACROS_OUTSIDE]


def test_a_tool_that_cannot_be_reviewed_after_is_not_cleared(tmp_path: Path, capsys) -> None:
    _write(tmp_path / "before", "t.xml", UNSAFE)
    (tmp_path / "after").mkdir()
    (tmp_path / "after" / "t.xml").write_text('<tool id="t" name="t" version="1.0"><command>')
    assert diff_main([str(tmp_path / "before"), str(tmp_path / "after"), "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    (tool,) = document["tools"]
    assert (tool["status"], tool["cleared"]) == ("unreviewable", [])
    assert document["totals"]["tools_unreviewable"] == 1
    assert diff_main([str(tmp_path / "before"), str(tmp_path / "after"), "--fail-on-introduced", "critical"]) == 1
    assert "no longer reviewable" in capsys.readouterr().err


def test_a_failed_review_after_is_unreviewable() -> None:
    failed = _tool("t", [])
    failed.assessment.status = "review_failed"
    diff = diff_scans(_scan(_tool("t", [_finding()])), _scan(failed))
    (tool,) = diff.tools
    assert (tool.status, tool.cleared) == ("unreviewable", [])
    assert gate_failures(diff, "critical")


def test_a_new_error_fails_the_gate(tmp_path: Path, capsys) -> None:
    _write(tmp_path / "before", "t.xml", FIXED)
    _write(tmp_path / "after", "t.xml", FIXED)
    (tmp_path / "after" / "new.xml").write_text('<tool id="new" name="new" version="1"><command>')
    assert diff_main([str(tmp_path / "before"), str(tmp_path / "after"), "--fail-on-introduced"]) == 1
    assert "new.xml" in capsys.readouterr().err


def test_summary_and_scan_count_a_review_that_raises_alike(tmp_path: Path, capsys, monkeypatch) -> None:
    from galaxy.tool_util.security import directory

    _write(tmp_path / "tools", "t.xml", UNSAFE)

    def raises(tool_source):
        raise ValueError("boom")

    monkeypatch.setattr(directory, "review_tool_source", raises)
    scan = scan_paths([str(tmp_path / "tools")])
    assert [t.assessment.status for t in scan.tools] == ["review_failed"] and scan.errors == []
    review_main(["--json", "--summary", str(tmp_path / "tools")])
    summary = json.loads(capsys.readouterr().out)[SUMMARY_KEY]
    assert (summary["tools"], summary["errors"]) == (1, 0)
    assert summary["assessments"]["by_status"]["review_failed"] == 1
