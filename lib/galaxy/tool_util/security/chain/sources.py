"""Where a chain's revisions come from: the Tool Shed, a local hg clone, a git directory, or archived trees.

Each source gives its :class:`Revision` list oldest first, each with a directory holding the repository's files at
that revision (test data left out). Trees are cached under ``cache``, keyed by node, and never expire: a
revision's content never changes.

The Tool Shed is read through the hg wire protocol, since its HTTP file and archive endpoints refuse automated
clients: ``hg clone -U`` once into the cache, ``hg pull`` only when a wanted changeset is missing, and one call of
``get_ordered_installable_revisions`` per run, whose answer is cached for offline runs. Network operations are
spaced at least ``min_interval`` seconds apart and carry a generic User-Agent. hg is a subprocess (``hg`` on PATH,
``--hg-cmd``, or the one in Galaxy's venv); it is not a dependency of galaxy-tool-util.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import time
import urllib.parse
import urllib.request
from collections.abc import (
    Iterable,
    Iterator,
    Sequence,
)
from dataclasses import dataclass
from typing import (
    Any,
    Final,
    Protocol,
)

from .model import ChainRepository
from ..vcs import (
    Commit,
    git_archive,
    git_commits,
    hg_archive,
    hg_command,
    hg_commits,
    hg_has,
    private_dir,
    run_hg,
    VcsError,
    write_private,
)

try:
    import fcntl
except ImportError:  # pragma: no cover - not POSIX
    fcntl = None  # type: ignore[assignment]

log = logging.getLogger(__name__)

DEFAULT_TOOL_SHED: Final = "https://toolshed.g2.bx.psu.edu"
USER_AGENT: Final = "galaxy-tool-security-chain"
SHORT: Final = 12
REPOSITORY_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
NODE = re.compile(r"^[0-9a-f]{12,40}$")


class SourceError(Exception):
    """A source cannot give its revisions: offline and not cached, an hg or git failure, or a bad name."""


@dataclass(frozen=True)
class Revision:
    node: str
    short: str
    tree: str
    rev: int | None = None
    time: str | None = None
    installable: bool | None = None
    # The changeset per-changeset tool patch overrides are chosen by: the hg node, None for git.
    changeset: str | None = None
    # The archived tree ``tree`` is part of, which macro imports must stay inside (``tree`` when None).
    root: str | None = None


class RevisionSource(Protocol):
    repository: ChainRepository

    def revisions(self) -> list[Revision]: ...


def default_cache() -> str:
    """``$XDG_CACHE_HOME/galaxy-tool-security`` (``~/.cache/galaxy-tool-security`` by default)."""
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "galaxy-tool-security")


@contextlib.contextmanager
def _locked(path: str) -> Iterator[None]:
    """An exclusive lock on ``path`` (created 0600), so two runs do not fetch into one repository at once."""
    private_dir(os.path.dirname(path))
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


class _Network:
    """Network operations spaced at least ``min_interval`` seconds apart; none at all when offline."""

    def __init__(self, offline: bool, min_interval: float) -> None:
        self.offline = offline
        self.min_interval = min_interval
        self._last = 0.0
        self.calls = 0

    def __call__(self, what: str) -> None:
        if self.offline:
            raise SourceError(f"offline and not cached: {what}")
        wait = self._last + self.min_interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        self.calls += 1


def fetch_json(url: str, timeout: float = 60) -> Any:
    """GET ``url`` as JSON with a generic User-Agent; tests replace this."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _matches(node: str, wanted: str) -> bool:
    return node.startswith(wanted) or wanted.startswith(node)


def _limit(commits: list[Commit], since: str | None) -> list[Commit]:
    """The commits from ``since`` (a node or its prefix) on; all of them without it."""
    if not since:
        return commits
    for i, commit in enumerate(commits):
        if _matches(commit.node, since):
            return commits[i:]
    raise SourceError(f"--since {since} is not a revision of the repository")


class ToolShedSource:
    """A Tool Shed repository, cloned and archived into ``cache``."""

    def __init__(
        self,
        owner: str,
        name: str,
        *,
        tool_shed: str = DEFAULT_TOOL_SHED,
        cache: str | None = None,
        offline: bool = False,
        min_interval: float = 1.0,
        hg_cmd: str | Sequence[str] | None = None,
        since: str | None = None,
        wanted: Iterable[str] = (),
        clone_url: str | None = None,
    ) -> None:
        if not (REPOSITORY_NAME.match(owner) and REPOSITORY_NAME.match(name)) or {owner, name} & {".", ".."}:
            raise SourceError(f"not a Tool Shed repository name: {owner}/{name}")
        self.owner, self.name = owner, name
        self.tool_shed = tool_shed.rstrip("/")
        self.host = urllib.parse.urlparse(self.tool_shed).netloc or self.tool_shed
        self.cache = os.path.abspath(cache or default_cache())
        self.network = _Network(offline, min_interval)
        self.hg_cmd = hg_cmd
        self.since = since
        self.wanted = list(wanted)
        self.clone_url = clone_url or f"{self.tool_shed}/repos/{owner}/{name}"
        self.repository = ChainRepository(kind="toolshed", tool_shed=self.host, owner=owner, name=name)

    def _base(self, *parts: str) -> str:
        return os.path.join(self.cache, "toolshed", self.host, *parts)

    def installable(self) -> list[str] | None:
        """The installable changesets, oldest first: asked once per run, else the cached answer, else None."""
        cached = self._base("installable", self.owner, f"{self.name}.json")
        if not self.network.offline:
            query = urllib.parse.urlencode({"owner": self.owner, "name": self.name})
            url = f"{self.tool_shed}/api/repositories/get_ordered_installable_revisions?{query}"
            self.network(url)
            try:
                answer = fetch_json(url)
                if isinstance(answer, list) and all(isinstance(c, str) for c in answer):
                    write_private(cached, json.dumps(answer).encode())
                    return answer
                log.warning("unexpected answer from %s: %r", url, answer)
            except Exception as e:
                log.warning("could not read the installable revisions of %s/%s: %s", self.owner, self.name, e)
        if os.path.exists(cached):
            with open(cached) as fh:
                return list(json.load(fh))
        return None

    def revisions(self) -> list[Revision]:
        try:
            hg = hg_command(self.hg_cmd)
        except VcsError as e:
            raise SourceError(str(e))
        installable = self.installable()
        clone = self._base("hg", self.owner, self.name)
        with _locked(self._base("locks", self.owner, f"{self.name}.lock")):
            try:
                self._clone_or_pull(hg, clone, [*(installable or []), *self.wanted])
                commits = _limit(hg_commits(hg, clone), self.since)
                revisions = []
                for commit in commits:
                    short = commit.node[:SHORT]
                    tree = self._base("trees", self.owner, self.name, commit.node)
                    if not os.path.isdir(tree):
                        hg_archive(hg, clone, commit.node, tree)
                    revisions.append(
                        Revision(
                            node=commit.node,
                            short=short,
                            tree=tree,
                            rev=commit.rev,
                            time=commit.time,
                            installable=(
                                None if installable is None else any(_matches(commit.node, c) for c in installable)
                            ),
                            changeset=commit.node,
                        )
                    )
            except VcsError as e:
                raise SourceError(str(e))
        return revisions

    def _clone_or_pull(self, hg: list[str], clone: str, wanted: list[str]) -> None:
        if not os.path.isdir(os.path.join(clone, ".hg")):
            self.network(f"Tool Shed clone of {self.owner}/{self.name}")
            private_dir(os.path.dirname(clone))
            tmp = clone + ".tmp"
            shutil.rmtree(tmp, ignore_errors=True)
            run_hg(hg, "clone", "-q", "-U", self.clone_url, tmp)
            os.rename(tmp, clone)
            return
        missing = [node for node in wanted if NODE.match(node) and not hg_has(hg, clone, node)]
        if missing:
            self.network(f"changesets {', '.join(m[:SHORT] for m in missing)} of {self.owner}/{self.name}")
            run_hg(hg, "-R", clone, "pull", "-q", self.clone_url)
            still = [node for node in missing if not hg_has(hg, clone, node)]
            if still:
                log.warning("changesets %s are not in %s", ", ".join(still), self.clone_url)


class HgSource:
    """A local hg clone; trees are archived into ``cache`` by node, with no network."""

    def __init__(
        self,
        path: str,
        *,
        cache: str | None = None,
        hg_cmd: str | Sequence[str] | None = None,
        since: str | None = None,
        repository: ChainRepository | None = None,
    ) -> None:
        self.path = os.path.abspath(path)
        self.cache = os.path.abspath(cache or default_cache())
        self.hg_cmd = hg_cmd
        self.since = since
        self.repository = repository or ChainRepository(kind="hg")
        self.repository.kind, self.repository.path = "hg", self.path

    def revisions(self) -> list[Revision]:
        try:
            hg = hg_command(self.hg_cmd)
            revisions = []
            for commit in _limit(hg_commits(hg, self.path), self.since):
                tree = os.path.join(self.cache, "hg", "trees", commit.node)
                if not os.path.isdir(tree):
                    with _locked(os.path.join(self.cache, "hg", "locks", f"{commit.node}.lock")):
                        if not os.path.isdir(tree):
                            hg_archive(hg, self.path, commit.node, tree)
                revisions.append(
                    Revision(
                        node=commit.node,
                        short=commit.node[:SHORT],
                        tree=tree,
                        rev=commit.rev,
                        time=commit.time,
                        changeset=commit.node,
                    )
                )
        except VcsError as e:
            raise SourceError(str(e))
        return revisions


class GitSource:
    """The commits of a git repository that touch ``subdir``, archived into ``cache``, with no network."""

    def __init__(
        self,
        path: str,
        subdir: str | None = None,
        *,
        revs: str | None = None,
        cache: str | None = None,
        since: str | None = None,
        repository: ChainRepository | None = None,
    ) -> None:
        self.path = os.path.abspath(path)
        self.subdir = subdir.strip("/") if subdir else None
        self.revs = revs
        self.cache = os.path.abspath(cache or default_cache())
        self.since = since
        self.repository = repository or ChainRepository(kind="git")
        self.repository.kind, self.repository.path, self.repository.subdir = "git", self.path, self.subdir

    def revisions(self) -> list[Revision]:
        key = hashlib.sha256((self.subdir or "").encode()).hexdigest()[:SHORT]
        revisions = []
        try:
            for commit in _limit(git_commits(self.path, self.revs, self.subdir), self.since):
                base = os.path.join(self.cache, "git", "trees", f"{commit.node}-{key}")
                if not os.path.isdir(base):
                    with _locked(os.path.join(self.cache, "git", "locks", f"{commit.node}-{key}.lock")):
                        if not os.path.isdir(base):
                            tmp = base + ".tmp"
                            shutil.rmtree(tmp, ignore_errors=True)
                            git_archive(self.path, commit.node, tmp, self.subdir)
                            os.rename(tmp, base)
                tree = os.path.join(base, self.subdir) if self.subdir else base
                private_dir(tree)
                revisions.append(
                    Revision(node=commit.node, short=commit.node[:SHORT], tree=tree, time=commit.time, root=base)
                )
        except VcsError as e:
            raise SourceError(str(e))
        return revisions


class TreeSource:
    """Directories named by changeset (``<dir>/<changeset>/``), such as earlier sweeps archived; no fetching.

    ``order`` lists the changesets oldest first (or their prefixes); without it, the directories are taken in name
    order, which is not history order, and the chain says so. Per-changeset tool patch overrides are chosen by the
    directory name, so a tree named by a 12-digit short node misses an override named by the full node.
    """

    def __init__(
        self,
        directory: str,
        *,
        order: Sequence[str] | None = None,
        repository: ChainRepository | None = None,
    ) -> None:
        self.directory = os.path.abspath(directory)
        self.order = list(order) if order else None
        self.repository = repository or ChainRepository(kind="trees")
        self.repository.kind, self.repository.path = "trees", self.directory

    def revisions(self) -> list[Revision]:
        if not os.path.isdir(self.directory):
            raise SourceError(f"{self.directory} is not a directory")
        names = sorted(n for n in os.listdir(self.directory) if os.path.isdir(os.path.join(self.directory, n)))
        if self.order is not None:
            chosen = []
            for wanted in self.order:
                found = [n for n in names if _matches(n, wanted)]
                if len(found) != 1:
                    raise SourceError(f"{wanted} names {len(found)} trees in {self.directory}")
                chosen.append(found[0])
            names = chosen
        return [
            Revision(
                node=name,
                short=name[:SHORT],
                tree=os.path.join(self.directory, name),
                changeset=name if NODE.match(name) else None,
            )
            for name in names
        ]


__all__ = (
    "DEFAULT_TOOL_SHED",
    "default_cache",
    "fetch_json",
    "GitSource",
    "HgSource",
    "Revision",
    "RevisionSource",
    "SourceError",
    "ToolShedSource",
    "TreeSource",
)
