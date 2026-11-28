"""Read tool repositories' history with git and Mercurial, treating their content as data.

git and hg run as subprocesses with no user or system configuration, so no hooks, extensions, aliases or
credential helpers of the person running them apply. Archived trees lose every symlink that resolves outside
them, and are made private (directories 0700, files 0600). Tool files are parsed afterwards, never run.
"""

from __future__ import annotations

import datetime
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass

# Test data is never needed to expand or review a tool, and is most of a repository's size.
TEST_DATA = "test-data"


class VcsError(Exception):
    """A git or hg command failed, or what it needs is missing."""


@dataclass(frozen=True)
class Commit:
    """A revision of a repository: its full node, local revision number (hg) and commit time (UTC, ISO 8601)."""

    node: str
    rev: int | None = None
    time: str | None = None


def private_dir(path: str) -> str:
    """Create ``path`` and its missing parents 0700, and return it."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def write_private(path: str, data: bytes) -> None:
    """Write ``path`` 0600 through a temporary file and a rename, so readers never see part of it."""
    private_dir(os.path.dirname(path) or ".")
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def secure_tree(root: str) -> None:
    """Remove the symlinks under ``root`` that resolve outside it; directories become 0700 and files 0600."""
    real = os.path.realpath(root)
    for directory, dirnames, filenames in os.walk(root):
        os.chmod(directory, 0o700)
        for name in [*dirnames, *filenames]:
            path = os.path.join(directory, name)
            if os.path.islink(path):
                if os.path.commonpath([real, os.path.realpath(path)]) != real:
                    os.unlink(path)
            elif name in filenames:
                os.chmod(path, 0o600)


def _last_line(output: bytes) -> str:
    lines = output.decode("utf-8", "replace").strip().splitlines()
    return lines[-1] if lines else "no output"


def _run(argv: Sequence[str], env: dict[str, str], what: str) -> bytes:
    try:
        result = subprocess.run(list(argv), capture_output=True, env=env, check=False)
    except FileNotFoundError:
        raise VcsError(f"{argv[0]} is not installed or not on PATH (needed to {what})")
    if result.returncode:
        raise VcsError(f"{what} failed: {_last_line(result.stderr)}")
    return result.stdout


# --- git ---


def git_env() -> dict[str, str]:
    """An environment for git with no system or global configuration and no prompts."""
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/nonexistent"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C",
    }


def run_git(repo: str, *args: str) -> bytes:
    return _run(["git", "-C", repo, *args], git_env(), f"git {args[0]} in {repo}")


def git_commits(repo: str, revs: str | None = None, path: str | None = None) -> list[Commit]:
    """The commits of ``revs`` (``A..B``, a rev, or HEAD's history) that touch ``path``, oldest first."""
    args = ["log", "--reverse", "--format=%H %ct", revs or "HEAD"]
    if path:
        args += ["--", path]
    commits = []
    for line in run_git(repo, *args).decode().splitlines():
        node, _, timestamp = line.partition(" ")
        commits.append(Commit(node=node, time=_iso(int(timestamp)) if timestamp else None))
    return commits


def git_resolve(repo: str, rev: str) -> str:
    return run_git(repo, "rev-parse", "--verify", "--end-of-options", f"{rev}^{{commit}}").decode().strip()


def git_archive(repo: str, rev: str, dest: str, subdir: str | None = None) -> str:
    """Extract ``subdir`` (or everything) of ``repo`` at ``rev`` into the new directory ``dest``, test data left out.

    Returns the directory holding ``subdir``'s content, under ``dest``.
    """
    pathspec = [subdir.strip("/")] if subdir else []
    node = git_resolve(repo, rev)
    if pathspec and not run_git(repo, "ls-tree", node, "--", *pathspec).strip():
        # The revision deleted the directory, or predates it.
        return private_dir(os.path.join(dest, *pathspec))
    excludes = [f":(exclude,glob){TEST_DATA}/**", f":(exclude,glob)**/{TEST_DATA}/**"]
    data = run_git(repo, "archive", "--format=tar", node, "--", *(pathspec or ["."]), *excludes)
    private_dir(dest)
    with tempfile.TemporaryFile() as fh:
        fh.write(data)
        fh.seek(0)
        with tarfile.open(fileobj=fh) as tar:
            _extract(tar, dest)
    secure_tree(dest)
    return os.path.join(dest, subdir.strip("/")) if subdir else dest


def _extract(tar: tarfile.TarFile, dest: str) -> None:
    """Extract regular files, directories and symlinks only, refusing members that leave ``dest``."""
    if hasattr(tarfile, "data_filter"):
        tar.extractall(dest, filter="data")
        return
    real = os.path.realpath(dest)  # pragma: no cover - Python before 3.11.4
    members = []
    for member in tar.getmembers():
        target = os.path.realpath(os.path.join(dest, member.name))
        if os.path.commonpath([real, target]) != real or not (member.isfile() or member.isdir() or member.issym()):
            continue
        members.append(member)
    tar.extractall(dest, members=members)


# --- Mercurial ---


def hg_command(hg_cmd: str | Sequence[str] | None = None) -> list[str]:
    """The hg to run: ``hg_cmd``, else ``hg`` on PATH, else the one beside this Python (a Galaxy venv has it)."""
    if hg_cmd:
        return hg_cmd.split() if isinstance(hg_cmd, str) else list(hg_cmd)
    if found := shutil.which("hg"):
        return [found]
    beside = os.path.join(os.path.dirname(sys.executable), "hg")
    if os.access(beside, os.X_OK):
        return [beside]
    raise VcsError("Tool Shed repositories are read with Mercurial: install it, or name it with --hg-cmd")


def hg_env() -> dict[str, str]:
    """An environment for hg with no user or system configuration (``HGRCPATH=""``) and plain output."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("HG")}
    env.update(HGRCPATH="", HGPLAIN="1", LC_ALL="C")
    return env


def run_hg(hg: Sequence[str], *args: str) -> bytes:
    return _run([*hg, *args], hg_env(), f"hg {args[0] if args[0] != '-R' else args[2]}")


def hg_commits(hg: Sequence[str], repo: str, revs: str = "all()") -> list[Commit]:
    """The changesets of ``revs`` in ``repo``, oldest first."""
    out = run_hg(hg, "-R", repo, "log", "-r", revs, "-T", "{rev} {node} {date|hgdate}\\n")
    commits = []
    for line in out.decode().splitlines():
        rev, node, timestamp, _offset = line.split()
        commits.append(Commit(node=node, rev=int(rev), time=_iso(int(float(timestamp)))))
    return sorted(commits, key=lambda c: c.rev or 0)


def hg_has(hg: Sequence[str], repo: str, node: str) -> bool:
    try:
        run_hg(hg, "-R", repo, "log", "-q", "-r", node, "-T", "{node}")
    except VcsError:
        return False
    return True


def hg_archive(hg: Sequence[str], repo: str, node: str, dest: str) -> str:
    """Archive ``repo`` at ``node`` into ``dest`` (created through ``.tmp`` and a rename), test data left out."""
    tmp = dest + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    private_dir(os.path.dirname(dest))
    run_hg(
        hg,
        "-R",
        repo,
        "archive",
        "-q",
        "--config",
        "ui.archivemeta=false",
        "-r",
        node,
        "-t",
        "files",
        "-X",
        f"rootglob:{TEST_DATA}/**",
        "-X",
        f"rootglob:**/{TEST_DATA}/**",
        tmp,
    )
    secure_tree(tmp)
    os.rename(tmp, dest)
    return dest


def _iso(timestamp: int) -> str:
    return datetime.datetime.fromtimestamp(timestamp, datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
