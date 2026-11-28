"""Follow a repository's tools across its revisions: their findings before and after the tool patches, where a
finding appears, where an upstream fix landed, where a patch applies or no longer matches, and which installable
or installed revisions are still exposed.

The source is a Tool Shed repository (OWNER/NAME, fetched with hg into the cache), a local hg clone (--hg), a
directory of a git repository (--git with --path), or directories of archived trees named by changeset (--trees).
Tool content is parsed as data, never run; hg and git run with no user or system configuration. The output names
findings of unfixed tools: do not paste it into public issues. The exit code is 1 with --fail-on-exposed when a
revision checked for exposure is exposed, 2 on an error, and 0 otherwise.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import Any
from urllib.parse import urlparse

import yaml

from .engine import build_chain
from .model import ChainRepository
from .sources import (
    default_cache,
    DEFAULT_TOOL_SHED,
    GitSource,
    HgSource,
    RevisionSource,
    SourceError,
    ToolShedSource,
    TreeSource,
)
from ..charsets import (
    HIGH,
    SEVERITIES,
)
from ..directory import offline_patch_database
from ..render import print_chain


def load_installed(path: str, owner: str | None = None, name: str | None = None) -> list[str]:
    """The installed changesets of a file: an ephemeris tool list (``tools: [{name, owner, revisions}]``, only
    the entries of ``owner``/``name`` when given), a YAML or JSON list, or one changeset per line."""
    with open(path) as fh:
        text = fh.read()
    try:
        document: Any = yaml.safe_load(text)
    except yaml.YAMLError:
        document = None
    if isinstance(document, dict) and isinstance(document.get("tools"), list):
        found = []
        for tool in document["tools"]:
            if owner and name and (tool.get("owner"), tool.get("name")) != (owner, name):
                continue
            found += [str(r) for r in tool.get("revisions") or []]
        return [r for r in found if r.strip()]
    if isinstance(document, list):
        return [str(r) for r in document if str(r).strip()]
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="galaxy-tool-security-chain", description=__doc__)
    parser.add_argument(
        "repository",
        nargs="?",
        help="OWNER/NAME of a Tool Shed repository: fetched when no other source is given, and naming the shed"
        " guids tool patches are matched by for --hg and --trees",
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--hg", metavar="PATH", help="a local hg clone")
    source.add_argument("--git", metavar="PATH", help="a local git repository (with --path)")
    source.add_argument("--trees", metavar="DIR", help="a directory of archived trees, one per changeset")
    parser.add_argument("--path", help="with --git: the directory of the tools in the repository")
    parser.add_argument(
        "--revs",
        help="with --git: the commits (A..B, default HEAD's history); with --trees: the changesets oldest first,"
        " comma-separated (default: name order)",
    )
    parser.add_argument("--tool-shed", default=DEFAULT_TOOL_SHED, help=f"Tool Shed URL (default {DEFAULT_TOOL_SHED})")
    parser.add_argument("--tool-id", action="append", default=[], help="only this tool id (repeatable)")
    parser.add_argument(
        "--tool-patch-path",
        action="append",
        dest="tool_patch_paths",
        help="tool patch collection (repeatable, in order); every op is applied",
    )
    parser.add_argument(
        "--installed",
        metavar="FILE",
        help="the installed changesets (an ephemeris tool list, or a list of changesets): marked, and the only"
        " revisions checked for exposure",
    )
    parser.add_argument("--installable-only", action="store_true", help="follow only the installable revisions")
    parser.add_argument("--since", metavar="CHANGESET", help="start at this revision")
    parser.add_argument(
        "--severity",
        choices=SEVERITIES,
        default=HIGH,
        help="findings at or above it make a revision outstanding or exposed (default high)",
    )
    parser.add_argument("--cache", default=None, help=f"cache directory (default {default_cache()})")
    parser.add_argument("--offline", action="store_true", help="use the cache only")
    parser.add_argument("--min-interval", type=float, default=1.0, help="seconds between network operations")
    parser.add_argument("--hg-cmd", help="the hg command to run")
    parser.add_argument("--json", action="store_true", help="print the chain as JSON (galaxy-tool-security-chain)")
    parser.add_argument(
        "--fail-on-exposed", action="store_true", help="exit 1 when a revision checked for exposure is exposed"
    )
    parser.add_argument("--verbose", "-v", action="store_true", help="log tool patch details")
    return parser


def _source(parser: argparse.ArgumentParser, args: argparse.Namespace) -> tuple[RevisionSource, list[str]]:
    owner = name = None
    if args.repository:
        owner, _, name = args.repository.partition("/")
        if not owner or not name or "/" in name:
            parser.error("the repository is OWNER/NAME")
    # Names the shed guids of the tools, which shed patch keys are matched by.
    named = ChainRepository(kind="toolshed", tool_shed=urlparse(args.tool_shed).netloc or args.tool_shed)
    named.owner, named.name = owner, name
    notes = []
    source: RevisionSource
    if args.git:
        if not args.path:
            parser.error("--git needs --path")
        source = GitSource(args.git, args.path, revs=args.revs, cache=args.cache, since=args.since, repository=named)
    elif args.path:
        parser.error("--path is for --git")
    elif args.hg:
        source = HgSource(args.hg, cache=args.cache, hg_cmd=args.hg_cmd, since=args.since, repository=named)
    elif args.trees:
        order = [r for r in (args.revs or "").split(",") if r] or None
        if order is None:
            notes.append("The trees are in name order, which need not be history order: give --revs.")
        source = TreeSource(args.trees, order=order, repository=named)
    elif owner and name:
        source = ToolShedSource(
            owner,
            name,
            tool_shed=args.tool_shed,
            cache=args.cache,
            offline=args.offline,
            min_interval=args.min_interval,
            hg_cmd=args.hg_cmd,
            since=args.since,
            wanted=load_installed(args.installed, owner, name) if args.installed else (),
        )
    else:
        parser.error("give OWNER/NAME, --hg, --git or --trees")
    if args.revs and not (args.git or args.trees):
        parser.error("--revs is for --git and --trees")
    return source, notes


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, stream=sys.stderr)
    source, notes = _source(parser, args)
    patch_db = None
    if args.tool_patch_paths:
        try:
            patch_db = offline_patch_database(args.tool_patch_paths)
        except ValueError as e:
            parser.error(str(e))
    repository = source.repository
    installed = load_installed(args.installed, repository.owner, repository.name) if args.installed else []
    try:
        revisions = source.revisions()
    except SourceError as e:
        print(f"galaxy-tool-security-chain: {e}", file=sys.stderr)
        return 2
    if args.installable_only:
        if all(r.installable is None for r in revisions):
            notes.append("Installability is not known for this source: --installable-only kept every revision.")
        else:
            revisions = [r for r in revisions if r.installable]
    cache = args.cache or default_cache()
    os.makedirs(cache, mode=0o700, exist_ok=True)
    chain = build_chain(
        revisions,
        repository=repository,
        patch_db=patch_db,
        tool_ids=args.tool_id,
        installed=installed,
        cache=cache,
        threshold=args.severity,
    )
    chain.notes.extend(notes)
    if args.json:
        sys.stdout.write(chain.model_dump_json(indent=1) + "\n")
    else:
        print_chain(chain)
    return 1 if args.fail_on_exposed and any(summary.exposed for summary in chain.summary) else 0


if __name__ == "__main__":
    sys.exit(main())
