"""Chain sources over local hg and git repositories: no network, no user configuration, private trees."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from galaxy.tool_util.security import vcs
from galaxy.tool_util.security.chain import sources
from galaxy.tool_util.security.chain.engine import build_chain
from galaxy.tool_util.security.chain.sources import (
    GitSource,
    HgSource,
    SourceError,
    ToolShedSource,
)
from galaxy.tool_util.security.vcs import (
    hg_command,
    hg_env,
    secure_tree,
    VcsError,
)

TOOL = """<tool id="t" name="t" version="1.0">
    <command><![CDATA[{command}]]></command>
    <inputs><param name="text" type="text"><sanitizer sanitize="false"/></param><param name="word" type="text"/></inputs>
    <outputs><data name="out" format="txt"/></outputs>
</tool>
"""


def _hg() -> list[str] | None:
    try:
        return hg_command()
    except VcsError:
        return None


HG = _hg()
needs_hg = pytest.mark.skipif(HG is None, reason="Mercurial is not installed")
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _run_hg(repo: Path, *args: str) -> str:
    assert HG is not None
    return subprocess.run(
        [*HG, "-R", str(repo), *args], check=True, capture_output=True, env=hg_env(), text=True
    ).stdout


def _hg_repo(tmp_path: Path) -> Path:
    assert HG is not None
    repo = tmp_path / "repo"
    subprocess.run([*HG, "init", str(repo)], check=True, env=hg_env())
    (repo / "t.xml").write_text(TOOL.format(command="echo '$text' > '$out'"))
    (repo / "test-data").mkdir()
    (repo / "test-data" / "big.txt").write_text("data")
    _run_hg(repo, "commit", "-q", "-A", "-u", "test", "-m", "unsafe")
    (repo / "t.xml").write_text(TOOL.format(command="echo '$word' > '$out'"))
    _run_hg(repo, "commit", "-q", "-u", "test", "-m", "fixed")
    return repo


def _nodes(repo: Path) -> list[str]:
    return _run_hg(repo, "log", "-r", "all()", "-T", "{node}\\n").split()


@needs_hg
def test_hg_source_archives_each_changeset_without_test_data(tmp_path: Path) -> None:
    repo = _hg_repo(tmp_path)
    revisions = HgSource(str(repo), cache=str(tmp_path / "cache")).revisions()
    assert [r.node for r in revisions] == _nodes(repo)
    assert [r.rev for r in revisions] == [0, 1]
    assert all(r.changeset == r.node and r.time and r.time.endswith("Z") for r in revisions)
    tree = Path(revisions[0].tree)
    assert (tree / "t.xml").exists() and not (tree / "test-data").exists() and not (tree / ".hg_archival.txt").exists()
    assert oct(tree.stat().st_mode & 0o777) == "0o700"
    assert oct((tree / "t.xml").stat().st_mode & 0o777) == "0o600"
    chain = build_chain(revisions, repository=HgSource(str(repo)).repository)
    assert [e.event for e in chain.events if e.rule == "shell-injection"] == ["finding_introduced", "fixed_upstream"]


@needs_hg
def test_hg_source_since(tmp_path: Path) -> None:
    repo = _hg_repo(tmp_path)
    second = _nodes(repo)[1]
    assert [r.node for r in HgSource(str(repo), cache=str(tmp_path / "c"), since=second[:12]).revisions()] == [second]
    with pytest.raises(SourceError):
        HgSource(str(repo), cache=str(tmp_path / "c"), since="f" * 12).revisions()


@needs_hg
def test_tool_shed_source_clones_once_and_reads_installable_revisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _hg_repo(tmp_path)
    nodes = _nodes(repo)
    asked = []

    def fetch(url: str, timeout: float = 60):
        asked.append(url)
        return [nodes[1][:12]]

    monkeypatch.setattr(sources, "fetch_json", fetch)
    cache = tmp_path / "cache"

    def source(**kwargs) -> ToolShedSource:
        return ToolShedSource(
            "owner",
            "repo",
            tool_shed="https://ts.example.org",
            cache=str(cache),
            min_interval=0,
            clone_url=str(repo),
            **kwargs,
        )

    online = source()
    revisions = online.revisions()
    assert [r.installable for r in revisions] == [False, True]
    assert asked == ["https://ts.example.org/api/repositories/get_ordered_installable_revisions?owner=owner&name=repo"]
    # One installable answer and one clone; the wanted changeset was in it, so no pull.
    assert online.network.calls == 2
    base = cache / "toolshed" / "ts.example.org"
    assert (base / "hg" / "owner" / "repo" / ".hg").is_dir()
    assert sorted(os.listdir(base / "trees" / "owner" / "repo")) == sorted(nodes)
    assert json.loads((base / "installable" / "owner" / "repo.json").read_text()) == [nodes[1][:12]]
    assert online.repository.tool_shed == "ts.example.org"

    offline = source(offline=True)
    assert [r.installable for r in offline.revisions()] == [False, True]
    assert offline.network.calls == 0 and len(asked) == 1


@needs_hg
def test_tool_shed_source_pulls_a_missing_installable_changeset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _hg_repo(tmp_path)
    monkeypatch.setattr(sources, "fetch_json", lambda url, timeout=60: [])
    cache = str(tmp_path / "cache")
    ToolShedSource("owner", "repo", cache=cache, min_interval=0, clone_url=str(repo)).revisions()
    (repo / "t.xml").write_text(TOOL.format(command="echo hi > '$out'"))
    _run_hg(repo, "commit", "-q", "-u", "test", "-m", "third")
    third = _nodes(repo)[2]
    monkeypatch.setattr(sources, "fetch_json", lambda url, timeout=60: [third[:12]])
    pulled = ToolShedSource("owner", "repo", cache=cache, min_interval=0, clone_url=str(repo))
    assert pulled.revisions()[-1].node == third
    assert pulled.network.calls == 2
    with pytest.raises(SourceError, match="offline and not cached: changesets"):
        ToolShedSource("owner", "repo", cache=cache, offline=True, clone_url=str(repo), wanted=["a" * 40]).revisions()


@needs_hg
def test_hg_runs_without_user_configuration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hgrc = tmp_path / "hgrc"
    hgrc.write_text("[hooks]\npre-archive = touch {}\n".format(tmp_path / "hooked"))
    monkeypatch.setenv("HGRCPATH", str(hgrc))
    monkeypatch.setenv("HGUSER", "someone")
    env = hg_env()
    assert (env["HGRCPATH"], env["HGPLAIN"]) == ("", "1") and "HGUSER" not in env
    repo = _hg_repo(tmp_path)
    assert HG is not None
    # The control: with the user's configuration, the hook runs.
    subprocess.run([*HG, "-R", str(repo), "archive", "-q", str(tmp_path / "control")], check=True, env=os.environ)
    assert (tmp_path / "hooked").exists()
    (tmp_path / "hooked").unlink()
    HgSource(str(repo), cache=str(tmp_path / "cache")).revisions()
    assert not (tmp_path / "hooked").exists()


def test_a_missing_hg_is_a_clear_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(vcs.shutil, "which", lambda name: None)
    monkeypatch.setattr(vcs.sys, "executable", str(tmp_path / "python"))
    with pytest.raises(SourceError, match="Mercurial"):
        HgSource(str(tmp_path)).revisions()


def test_secure_tree_removes_symlinks_that_leave_it(tmp_path: Path) -> None:
    outside = tmp_path / "secret"
    outside.write_text("secret")
    tree = tmp_path / "tree"
    (tree / "sub").mkdir(parents=True)
    (tree / "macros.xml").write_text("<macros/>")
    (tree / "sub" / "escape.xml").symlink_to(outside)
    (tree / "sub" / "inside.xml").symlink_to(tree / "macros.xml")
    (tree / "up").symlink_to("..")
    secure_tree(str(tree))
    assert not (tree / "sub" / "escape.xml").is_symlink() and not (tree / "up").is_symlink()
    assert (tree / "sub" / "inside.xml").is_symlink()
    assert oct((tree / "macros.xml").stat().st_mode & 0o777) == "0o600"


def _git(repo: Path, *args: str) -> str:
    env = {
        **vcs.git_env(),
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.org",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.org",
    }
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env, text=True).stdout


@needs_git
def test_git_source_follows_the_commits_of_a_directory(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    tools = repo / "tools" / "t"
    tools.mkdir(parents=True)
    (tools / "t.xml").write_text(TOOL.format(command="echo '$text' > '$out'"))
    (tools / "test-data").mkdir()
    (tools / "test-data" / "big.txt").write_text("data")
    (repo / "elsewhere.txt").write_text("x")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "unsafe")
    (repo / "elsewhere.txt").write_text("y")
    _git(repo, "commit", "-q", "-am", "elsewhere")
    (tools / "t.xml").write_text(TOOL.format(command="echo '$word' > '$out'"))
    _git(repo, "commit", "-q", "-am", "fixed")
    _git(repo, "rm", "-q", "-r", "tools")
    _git(repo, "commit", "-q", "-m", "removed")
    source = GitSource(str(repo), "tools/t", cache=str(tmp_path / "cache"))
    revisions = source.revisions()
    # The commit elsewhere does not touch the directory; the removal does, and leaves it empty.
    assert len(revisions) == 3
    assert (Path(revisions[0].tree) / "t.xml").exists() and not (Path(revisions[0].tree) / "test-data").exists()
    assert os.listdir(revisions[2].tree) == []
    assert all(r.changeset is None for r in revisions)
    chain = build_chain(revisions, repository=source.repository)
    assert chain.repository.kind == "git" and chain.repository.subdir == "tools/t"
    assert [e.event for e in chain.events if e.rule == "shell-injection"] == ["finding_introduced", "fixed_upstream"]
    head = _git(repo, "rev-parse", "HEAD~1").strip()
    limited = GitSource(str(repo), "tools/t", revs="HEAD~3..HEAD~1", cache=str(tmp_path / "cache")).revisions()
    assert [r.node for r in limited] == [head]


@needs_git
def test_git_source_drops_symlinks_that_leave_the_repository(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    (repo / "tools" / "t.xml").write_text(TOOL.format(command="echo '$text' > '$out'"))
    (repo / "tools" / "escape.xml").symlink_to("/etc/hostname")
    (repo / "tools" / "up.xml").symlink_to("../../outside.xml")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "links")
    (revision,) = GitSource(str(repo), "tools", cache=str(tmp_path / "cache")).revisions()
    assert sorted(os.listdir(revision.tree)) == ["t.xml"]
