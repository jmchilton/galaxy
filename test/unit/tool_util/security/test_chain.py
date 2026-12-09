"""The chain engine over archived trees: contents, patch states per changeset, events, exposure and the cache."""

import hashlib
import json
import os
from pathlib import Path

import pytest

from galaxy.tool_util.parser import get_tool_source
from galaxy.tool_util.security.chain import engine
from galaxy.tool_util.security.chain.__main__ import (
    load_installed,
    main,
)
from galaxy.tool_util.security.chain.engine import (
    build_chain,
    expanded_sha256,
)
from galaxy.tool_util.security.chain.model import (
    CHAIN_FORMAT_VERSION,
    ChainRepository,
    ToolChain,
)
from galaxy.tool_util.security.chain.sources import (
    SourceError,
    ToolShedSource,
    TreeSource,
)
from galaxy.tool_util.security.directory import offline_patch_database
from galaxy.tool_util.unittest_utils.tool_patches import (
    replace_text_op,
    security_patch,
    write_collection,
)

TOOL = """<tool id="t" name="t" version="{version}">
    <command><![CDATA[{command}]]></command>
    <inputs>
        <param name="text" type="text"><sanitizer sanitize="false"/></param>
        <param name="word" type="text"/>
    </inputs>
    <outputs><data name="out" format="txt"/></outputs>
</tool>
"""
UNSAFE = "echo '$text' > '$out'"
DRIFTED = "echo '$text' > '$out' && echo done >> '$out'"
FIXED = "echo '$word' > '$out'"
R = [str(i) * 12 for i in range(6)]
# r0 and r1 hold the same content; r1 has its own per-changeset override.
HISTORY = [
    (R[0], "1.0", UNSAFE),
    (R[1], "1.0", UNSAFE),
    (R[2], "1.0", DRIFTED),
    (R[3], "1.0", FIXED),
    (R[4], "2.0", FIXED),
    (R[5], "2.0", FIXED),
]
DOC = "Jobs whose text held quotes now print 'word' instead."
KEY = "owner/repo/t"
REPOSITORY = ChainRepository(kind="trees", tool_shed="toolshed.example.org", owner="owner", name="repo")
VERSION_FILE = security_patch([replace_text_op("command", "'$text'", "'$word'")], "unusual_inputs", DOC)
OVERRIDE = security_patch([replace_text_op("command", "echo '$text'", "echo '$word'")], "unusual_inputs", DOC)
MISMATCHED = security_patch([replace_text_op("command", "no such text", "other")], "unusual_inputs", DOC)


def _trees(tmp_path: Path, history=HISTORY) -> Path:
    root = tmp_path / "trees"
    for node, version, command in history:
        tool_dir = root / node / "t"
        tool_dir.mkdir(parents=True)
        (tool_dir / "t.xml").write_text(TOOL.format(version=version, command=command))
        (root / node / "README").write_text("not a tool")
    return root


def _db(tmp_path: Path):
    files = {
        f"{KEY}/1.0.yml": VERSION_FILE,
        f"{KEY}/1.0/@{R[1]}.yml": OVERRIDE,
        f"{KEY}/2.0.yml": MISMATCHED,
    }
    return offline_patch_database([str(write_collection(tmp_path / "c", files))])


def _chain(tmp_path: Path, patched: bool = True, **kwargs) -> ToolChain:
    revisions = TreeSource(str(_trees(tmp_path)), order=R).revisions()
    return build_chain(revisions, repository=REPOSITORY, patch_db=_db(tmp_path) if patched else None, **kwargs)


def _events(chain: ToolChain, kind: str) -> list[tuple]:
    return [(e.revision, e.last_revision, e.rule) for e in chain.events if e.event == kind]


def test_contents_are_grouped_by_id_version_and_expanded_digest(tmp_path: Path) -> None:
    chain = _chain(tmp_path)
    assert (chain.format, chain.format_version) == ("galaxy-tool-security-chain", 1)
    assert [r.short for r in chain.revisions] == R
    assert [(c.version, c.revisions) for c in chain.contents] == [
        ("1.0", [R[0], R[1]]),
        ("1.0", [R[2]]),
        ("1.0", [R[3]]),
        ("2.0", [R[4], R[5]]),
    ]
    first = chain.contents[0]
    unsafe = get_tool_source(str(tmp_path / "trees" / R[0] / "t" / "t.xml"))
    assert first.expanded_sha256 == expanded_sha256(unsafe)
    assert first.path == "t/t.xml"
    assert first.assessment.guid == "toolshed.example.org/repos/owner/repo/t/1.0"
    assert ToolChain.model_validate_json(chain.model_dump_json()) == chain


def test_patch_states_and_the_override_chosen_by_changeset(tmp_path: Path) -> None:
    chain = _chain(tmp_path)
    first = chain.contents[0]
    assert [(s.state, s.path) for s in first.assessment.patches] == [("applied", f"patches/{KEY}/1.0.yml")]
    (override,) = first.overrides
    assert override.revisions == [R[1]]
    assert [(s.state, s.path) for s in override.assessment.patches] == [("applied", f"patches/{KEY}/1.0/@{R[1]}.yml")]
    assert first.assessment_at(R[1]) is override.assessment
    assert [s.state for s in chain.contents[2].assessment.patches] == ["already_applied"]
    assert [s.state for s in chain.contents[3].assessment.patches] == ["mismatch"]


def test_summary_lists_known_fixed_versions_only(tmp_path: Path) -> None:
    advisory = {"vulnerable": True, "action": "info", "code": "review_finding", "reason": "r"}
    files = {
        f"{KEY}/1.0.yml": {**VERSION_FILE, "advisory": {**advisory, "fixed_in": "2.0", "action": "upgrade"}},
        f"{KEY}/2.0.yml": {
            "format_version": 1,
            "kind": "security",
            "upstream": [],
            "advisory": {**advisory, "fixed_in": "none"},
        },
    }
    patch_db = offline_patch_database([str(write_collection(tmp_path / "c", files))])
    revisions = TreeSource(str(_trees(tmp_path)), order=R).revisions()
    chain = build_chain(revisions, repository=REPOSITORY, patch_db=patch_db)
    assert [s.state for s in chain.contents[3].assessment.patches] == ["advisory"]
    (summary,) = chain.summary
    assert summary.advisory_fixed_in == ["2.0"]


def test_events(tmp_path: Path) -> None:
    chain = _chain(tmp_path)
    assert (R[0], None, "shell-injection") in _events(chain, "finding_introduced")
    assert (R[3], None, "shell-injection") in _events(chain, "fixed_upstream")
    assert "shell-injection" not in {rule for _, _, rule in _events(chain, "finding_introduced")[1:]}
    # The version file applies at r0 and r2; r1 uses its override.
    applies = [(e.revision, e.last_revision, e.patch) for e in chain.events if e.event == "patch_applies"]
    assert applies == [
        (R[0], R[0], f"test-patches:patches/{KEY}/1.0.yml"),
        (R[1], R[1], f"test-patches:patches/{KEY}/1.0/@{R[1]}.yml"),
        (R[2], R[2], f"test-patches:patches/{KEY}/1.0.yml"),
    ]
    assert _events(chain, "patch_already_applied") == [(R[3], R[3], None)]
    assert _events(chain, "patch_mismatch") == [(R[4], R[5], None)]
    assert [e.revision for e in chain.events if e.event == "same_version_drift"] == [R[2], R[3]]
    # No installability known: the last revision is checked, and its security patch does not match.
    assert _events(chain, "exposed") == [(R[5], None, None)]
    (summary,) = chain.summary
    assert summary.exposed == [R[5]]
    assert summary.covered == [R[0], R[1], R[2]]
    assert summary.outstanding == []
    assert [(f.rule, f.revision) for f in summary.fixed_upstream if f.rule == "shell-injection"] == [
        ("shell-injection", R[3])
    ]


def test_failing_checks_make_a_revision_exposed(tmp_path: Path) -> None:
    check = {"absent": {"path": "command", "pattern": r"\$word", "reason": "The word reaches the output."}}
    files = {f"{KEY}/1.0.yml": VERSION_FILE, f"{KEY}/2.0.yml": {**VERSION_FILE, "checks": [check]}}
    patch_db = offline_patch_database([str(write_collection(tmp_path / "c", files))])
    revisions = TreeSource(str(_trees(tmp_path)), order=R).revisions()
    chain = build_chain(revisions, repository=REPOSITORY, patch_db=patch_db)
    assert [s.state for s in chain.contents[-1].assessment.patches] == ["already_applied", "exposed"]
    (summary,) = chain.summary
    assert summary.exposed == [R[5]]
    assert [e.detail for e in chain.events if e.event == "exposed"] == ["checks of test-patches fail"]


def test_installed_revisions_are_marked_and_the_only_ones_checked(tmp_path: Path) -> None:
    chain = _chain(tmp_path, patched=False, installed=[R[0], R[4] + "0" * 28])
    assert [r.short for r in chain.revisions if r.installed] == [R[0], R[4]]
    (summary,) = chain.summary
    assert summary.exposed == [R[0]]
    assert summary.outstanding == [R[0], R[1], R[2]]
    assert summary.covered == []


def test_installable_revisions_are_checked(tmp_path: Path) -> None:
    revisions = TreeSource(str(_trees(tmp_path)), order=R).revisions()
    revisions = [r.__class__(**{**r.__dict__, "installable": r.short in (R[1], R[3])}) for r in revisions]
    chain = build_chain(revisions, repository=REPOSITORY)
    assert chain.summary[0].exposed == [R[1]]


def test_threshold(tmp_path: Path) -> None:
    chain = _chain(tmp_path, patched=False, installed=[R[0]], threshold="critical")
    assert chain.summary[0].exposed == [] and chain.threshold == "critical"
    assert chain.contents[0].assessment.dispositions["shell-injection"] == "below_threshold"


def test_each_content_is_reviewed_once_and_cached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    original = engine._review

    def spy(tool_source, *args):
        calls.append(tool_source.parse_version())
        return original(tool_source, *args)

    monkeypatch.setattr(engine, "_review", spy)
    cache = tmp_path / "cache"
    _chain(tmp_path, cache=str(cache))
    # Six revisions, five (content, patch files) pairs: r5 repeats r4.
    assert len(calls) == 5
    assert all(oct(p.stat().st_mode & 0o777) == "0o600" for p in (cache / "reviews").iterdir())
    calls.clear()
    revisions = TreeSource(str(tmp_path / "trees"), order=R).revisions()
    again = build_chain(revisions, repository=REPOSITORY, patch_db=_db(tmp_path / "again"), cache=str(cache))
    assert calls == []
    assert again.summary == _chain(tmp_path / "fresh").summary


def test_tool_ids_and_parse_errors(tmp_path: Path) -> None:
    trees = _trees(tmp_path)
    (trees / R[0] / "t" / "broken.xml").write_text('<tool id="b" name="b" version="1"><command>')
    other = trees / R[0] / "u.xml"
    other.write_text(TOOL.format(version="1.0", command=UNSAFE).replace('id="t"', 'id="u"'))
    chain = build_chain(TreeSource(str(trees), order=R).revisions(), repository=REPOSITORY)
    assert {c.tool_id for c in chain.contents} == {"t", "u"}
    assert [(e.revision, e.path) for e in chain.errors] == [(R[0], "t/broken.xml")]
    only = build_chain(TreeSource(str(trees), order=R).revisions(), repository=REPOSITORY, tool_ids=["u"])
    assert {c.tool_id for c in only.contents} == {"u"}


def test_tree_source_order(tmp_path: Path) -> None:
    trees = _trees(tmp_path)
    assert [r.short for r in TreeSource(str(trees)).revisions()] == R
    assert [r.short for r in TreeSource(str(trees), order=[R[2], R[0][:6]]).revisions()] == [R[2], R[0]]
    with pytest.raises(SourceError):
        TreeSource(str(trees), order=["f" * 12]).revisions()


def test_offline_without_a_cache_names_what_is_missing(tmp_path: Path) -> None:
    source = ToolShedSource("owner", "repo", cache=str(tmp_path), offline=True, hg_cmd="true")
    with pytest.raises(SourceError, match="offline and not cached: Tool Shed clone of owner/repo"):
        source.revisions()


def test_tool_shed_names_are_checked() -> None:
    with pytest.raises(SourceError):
        ToolShedSource("..", "repo")


def test_load_installed(tmp_path: Path) -> None:
    ephemeris = tmp_path / "tools.yml"
    ephemeris.write_text(
        "tools:\n- {name: repo, owner: owner, revisions: [abc, def]}\n- {name: other, owner: owner, revisions: [x]}\n"
    )
    assert load_installed(str(ephemeris), "owner", "repo") == ["abc", "def"]
    assert load_installed(str(ephemeris)) == ["abc", "def", "x"]
    plain = tmp_path / "list.txt"
    plain.write_text("# installed\nabc\n\ndef\n")
    assert load_installed(str(plain)) == ["abc", "def"]


def test_cli_over_trees(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    trees = _trees(tmp_path)
    collection = tmp_path / "c"
    _db(tmp_path)
    argv = ["owner/repo", "--trees", str(trees), "--revs", ",".join(R), "--cache", str(tmp_path / "cache")]
    assert (
        main([*argv, "--json", "--tool-patch-path", str(collection), "--tool-shed", "https://toolshed.example.org"])
        == 0
    )
    document = json.loads(capsys.readouterr().out)
    assert document["repository"]["kind"] == "trees"
    assert document["contents"][0]["assessment"]["guid"] == "toolshed.example.org/repos/owner/repo/t/1.0"
    assert {e["event"] for e in document["events"]} >= {"finding_introduced", "patch_applies", "exposed"}
    assert main([*argv, "--tool-patch-path", str(collection), "--fail-on-exposed"]) == 1
    text = capsys.readouterr().out
    assert text.splitlines()[0] == "trees: toolshed.g2.bx.psu.edu/owner/repo"
    assert f"{R[0]}" in text and "patch_applies" in text and "exposed at" in text


def test_cli_notes_trees_in_name_order(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    trees = _trees(tmp_path)
    main(["--trees", str(trees), "--json", "--cache", str(tmp_path / "cache")])
    assert any("name order" in note for note in json.loads(capsys.readouterr().out)["notes"])


def test_cli_usage_errors(tmp_path: Path) -> None:
    for argv in (["--git", str(tmp_path)], ["--path", "x", "--trees", str(tmp_path)], [], ["--hg", "x", "--revs", "a"]):
        with pytest.raises(SystemExit) as raised:
            main(argv)
        assert raised.value.code == 2


def test_chain_json_is_versioned() -> None:
    # Consumers (the patch database's changeset scan) read the chain: change its shape, bump the version, re-pin.
    schema = json.dumps(ToolChain.model_json_schema(), sort_keys=True)
    assert (CHAIN_FORMAT_VERSION, hashlib.md5(schema.encode()).hexdigest()) == (1, "7079067bd31bc1c281647c7e5f27a277")


# --- after the phase 2 review ---


def test_outstanding_follows_the_refusal_rule(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Outstanding, covered and exposed read the assessment layer's refusal rule, not their own severity test.
    from galaxy.tool_util.security.refusal import StaticReview

    monkeypatch.setattr(StaticReview, "refused_rules", lambda self, threshold: [])
    chain = _chain(tmp_path, patched=False, installed=[R[0]])
    (summary,) = chain.summary
    assert (summary.outstanding, summary.covered, summary.exposed) == ([], [], [])


def test_interactive_tools_are_left_out(tmp_path: Path) -> None:
    history = [(R[0], "1.0", UNSAFE)]
    trees = _trees(tmp_path, history)
    path = trees / R[0] / "t" / "t.xml"
    path.write_text(path.read_text().replace('version="1.0"', 'version="1.0" tool_type="interactive"'))
    chain = build_chain(TreeSource(str(trees)).revisions(), repository=REPOSITORY)
    assessment = chain.contents[0].assessment
    assert (assessment.status, assessment.exclusion) == ("excluded", "it is an interactive tool")
    assert chain.summary[0].exposed == [] and chain.summary[0].outstanding == []


def test_macros_imported_from_outside_the_tree_are_errors(tmp_path: Path) -> None:
    (tmp_path / "outside.xml").write_text('<macros><token name="@X@">x</token></macros>')
    trees = _trees(tmp_path, [(R[0], "1.0", UNSAFE)])
    path = trees / R[0] / "t" / "t.xml"
    path.write_text(
        path.read_text().replace("<inputs>", "<macros><import>../../../outside.xml</import></macros><inputs>")
    )
    chain = build_chain(TreeSource(str(trees)).revisions(), repository=REPOSITORY)
    assert chain.contents == []
    assert [(e.revision, e.path) for e in chain.errors] == [(R[0], "t/t.xml")]
    assert "outside the archived tree" in chain.errors[0].error


def test_a_failed_review_is_unknown_not_fixed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = engine._review

    def review(tool_source, *args):
        result = original(tool_source, *args)
        if "done" in tool_source.to_string():
            return result.model_copy(update={"status": "review_failed", "review": None, "severities": {}})
        return result

    monkeypatch.setattr(engine, "_review", review)
    history = [(R[0], "1.0", UNSAFE), (R[1], "1.0", DRIFTED), (R[2], "1.0", UNSAFE)]
    chain = build_chain(TreeSource(str(_trees(tmp_path, history))).revisions(), repository=REPOSITORY, installed=[R[1]])
    assert _events(chain, "fixed_upstream") == []
    assert chain.summary[0].exposed == [R[1]]
    assert "review failed" in next(e.detail for e in chain.events if e.event == "exposed")


def test_the_review_cache_is_keyed_by_the_patch_engine_version(tmp_path: Path) -> None:
    from galaxy.tool_util.patches.database import ENGINE_VERSION

    _chain(tmp_path, cache=str(tmp_path / "cache"))
    names = os.listdir(tmp_path / "cache" / "reviews")
    assert names and all(f"-{ENGINE_VERSION}-" in name for name in names)


def test_load_installed_ignores_empty_entries(tmp_path: Path) -> None:
    listed = tmp_path / "list.yml"
    listed.write_text("- ''\n- abc\n")
    assert load_installed(str(listed)) == ["abc"]


def test_a_guarded_script_is_checked_in_each_revision(tmp_path: Path) -> None:
    # The same tool XML in both revisions; the script the patch is written for differs in the second.
    trees = _trees(tmp_path, history=[(R[0], "1.0", UNSAFE), (R[1], "1.0", UNSAFE)])
    (trees / R[0] / "t" / "s.py").write_text("print('installed')\n")
    (trees / R[1] / "t" / "s.py").write_text("print('changed')\n")
    guard = {"path": "s.py", "sha256": hashlib.sha256(b"print('installed')\n").hexdigest()}
    collection = write_collection(tmp_path / "c", {f"{KEY}/1.0.yml": {**VERSION_FILE, "script_sha256": guard}})
    revisions = TreeSource(str(trees), order=R[:2]).revisions()
    for cache in (str(tmp_path / "cache"), str(tmp_path / "cache")):
        chain = build_chain(
            revisions, repository=REPOSITORY, patch_db=offline_patch_database([str(collection)]), cache=cache
        )
        (content,) = chain.contents
        assert content.revisions == [R[0], R[1]]
        assert [s.state for s in content.assessment.patches] == ["applied"]
        (override,) = content.overrides
        assert override.revisions == [R[1]]
        assert [s.state for s in override.assessment.patches] == ["mismatch"]
