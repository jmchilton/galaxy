"""Every entry of Galaxy's stock exclusions names one of its own tools and excludes exactly the finding reviewed."""

import json
import os
from collections import defaultdict

import pytest

from galaxy.tool_util.loader_directory import (
    find_possible_tools_from_path,
    looks_like_a_tool_xml,
)
from galaxy.tool_util.parser import get_tool_source
from galaxy.tool_util.parser.util import parse_tool_version_with_defaults
from galaxy.tool_util.security import review_tool_source
from galaxy.tool_util.security.__main__ import main
from galaxy.tool_util.security.exclusions import (
    apply_exclusions,
    Exclusion,
    load_exclusions,
    STOCK_EXCLUSIONS_PATH,
)
from galaxy.util import galaxy_directory

# Where Galaxy's own tools are: the tools of its sample tool conf, its own tools and the datatype converters.
STOCK_TOOL_DIRECTORIES = ("tools", os.path.join("lib", "galaxy", "tools"), os.path.join("lib", "galaxy", "datatypes"))
ROOT = galaxy_directory()
# The entries whose finding the review merged from more than one place of the value (Finding.more_lines), with
# the number of places reviewed. A place the review merges in later is one the reviewer never saw.
REVIEWED_PLACES = {
    ("MAF_To_Fasta1", "1.0.1", "option-injection", "command", "$fasta_target_type.species"): 2,
}


def _stock_tools() -> dict[tuple[str, str], list[str]]:
    """The XML tool files of each stock tool id and version (more than one when two files share both)."""
    tools: dict[tuple[str, str], list[str]] = defaultdict(list)
    for directory in STOCK_TOOL_DIRECTORIES:
        for path in find_possible_tools_from_path(os.path.join(ROOT, directory), recursive=True):
            if looks_like_a_tool_xml(path):
                source = get_tool_source(path)
                tool_id = source.parse_id() or ""
                # The version Galaxy gives the tool, as the review's report has it.
                tools[(tool_id, parse_tool_version_with_defaults(tool_id, source))].append(path)
    return tools


def _describe(entry: Exclusion) -> str:
    match = entry.match
    return (
        f"{{tool_id: {entry.tool_id}, version: {entry.version!r},"
        f" match: {{rule: {match.rule}, location: {match.location}, expr: {match.expr!r}}}}}"
    )


@pytest.mark.skipif(not os.path.isdir(os.path.join(ROOT, "tools")), reason="needs Galaxy's tools directory")
def test_stock_exclusions_each_match_the_reviewed_finding_of_a_stock_tool() -> None:
    exclusions = load_exclusions(STOCK_EXCLUSIONS_PATH)
    tools = _stock_tools()
    missing, stale, too_many = [], [], []
    for (tool_id, version), entries in _by_tool(exclusions.exclusions).items():
        paths = tools.get((tool_id, version))
        if not paths:
            missing += [_describe(e) for e in entries]
            continue
        for path in paths:
            report = review_tool_source(get_tool_source(path))
            apply_exclusions(report, [exclusions], tool_id, version)
            for entry in entries:
                key = entry.match.key
                matched = [e for e in report.excluded if (e.finding.rule, e.finding.location, e.finding.expr) == key]
                where = f"{_describe(entry)}  # {os.path.relpath(path, ROOT)}"
                places = [line for e in matched for line in (e.finding.line, *e.finding.more_lines)]
                if not matched:
                    stale.append(where)
                elif len(places) != REVIEWED_PLACES.get((tool_id, version, *key), 1):
                    too_many.append(f"{where}, lines {', '.join(str(line) for line in places)}")
    sections = [
        ("Remove, or move to the tool's new version, entries for a tool id and version that isn't found:", missing),
        ("Remove entries that exclude no finding (the tool or the analyser changed):", stale),
        (
            (
                "Re-review entries that now match more places than were reviewed, all of which they would hide"
                " (then update REVIEWED_PLACES):"
            ),
            too_many,
        ),
    ]
    problems = "".join(f"\n{title}\n  " + "\n  ".join(found) for title, found in sections if found)
    assert not problems, f"stock_exclusions.yml no longer fits Galaxy's tools.{problems}"


def _by_tool(entries: list[Exclusion]) -> dict[tuple[str, str], list[Exclusion]]:
    by_tool: dict[tuple[str, str], list[Exclusion]] = defaultdict(list)
    for entry in entries:
        by_tool[(entry.tool_id, entry.version)].append(entry)
    return by_tool


def test_cli_applies_the_stock_exclusions_to_galaxy_s_own_tools_only(tmp_path, capsys):
    stock = os.path.join(ROOT, "tools", "filters", "axt_to_fasta.xml")
    if not os.path.exists(stock):
        pytest.skip("needs Galaxy's tools directory")
    copy = tmp_path / "axt_to_fasta.xml"
    copy.write_text(open(stock).read())
    main(["--json", stock, str(copy)])
    reports = json.loads(capsys.readouterr().out)
    assert {f["expr"] for f in reports[stock]["excluded"]} == {"$dbkey_1", "$dbkey_2"}
    assert reports[str(copy)]["excluded"] == []
