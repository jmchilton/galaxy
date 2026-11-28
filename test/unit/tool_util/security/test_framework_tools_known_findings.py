"""The review of the framework test tools gives exactly the accepted results in framework_tools_known_findings.yml."""

import os
from collections import Counter

import yaml

from galaxy.tool_util.loader_directory import (
    find_possible_tools_from_path,
    looks_like_a_tool_xml,
)
from galaxy.tool_util.parser import get_tool_source
from galaxy.tool_util.security import review_tool_source
from galaxy.tool_util.security.report import VULNERABILITY
from ._util import FUNCTIONAL_TOOLS

KNOWN_FINDINGS = os.path.join(os.path.dirname(__file__), "framework_tools_known_findings.yml")

Key = tuple[str, str, str]


def _reviewed() -> tuple[Counter[Key], set[str]]:
    """Each XML tool's vulnerability findings, counted by tool, rule and severity, and the tools not fully analysed.

    YAML and CWL tools are left out: the review reads only XML tools' templates. A tool that fails to load raises.
    """
    findings: Counter[Key] = Counter()
    unanalysed: set[str] = set()
    for path in find_possible_tools_from_path(FUNCTIONAL_TOOLS, recursive=True):
        if not looks_like_a_tool_xml(path):
            continue
        tool = os.path.relpath(path, FUNCTIONAL_TOOLS)
        report = review_tool_source(get_tool_source(path))
        if report.unanalyzed:
            unanalysed.add(tool)
        for finding in report.findings:
            if finding.kind == VULNERABILITY:
                findings[(tool, finding.rule, finding.severity)] += 1
    return findings, unanalysed


def _accepted() -> tuple[Counter[Key], set[str]]:
    with open(KNOWN_FINDINGS) as f:
        known = yaml.safe_load(f)
    reasons = set(known["reasons"])
    findings: Counter[Key] = Counter()
    for entry in known["findings"]:
        key = (entry["tool"], entry["rule"], entry["severity"])
        assert key not in findings, f"listed twice: {key}"
        findings[key] = entry["count"]
    unanalysed = {entry["tool"] for entry in known["unanalysed"]}
    used = {entry["reason"] for entry in known["findings"] + known["unanalysed"]}
    assert used <= reasons, f"reasons not described: {sorted(used - reasons)}"
    assert reasons <= used, f"reasons no entry uses: {sorted(reasons - used)}"
    return findings, unanalysed


def _describe(key: Key, count: int) -> str:
    tool, rule, severity = key
    return f"{{tool: {tool}, rule: {rule}, severity: {severity}, count: {count}}}"


def test_framework_tools_have_only_the_known_findings() -> None:
    accepted, accepted_unanalysed = _accepted()
    found, unanalysed = _reviewed()
    unlisted = [_describe(key, count) for key, count in sorted(found.items()) if accepted.get(key) != count]
    stale = [_describe(key, count) for key, count in sorted(accepted.items()) if found.get(key) != count]
    assert not unlisted and not stale, (
        "The review's findings on test/functional/tools differ from framework_tools_known_findings.yml.\n"
        "Found but not listed with this count:\n  " + "\n  ".join(unlisted) + "\n"
        "Listed but not found with this count:\n  " + "\n  ".join(stale)
    )
    assert unanalysed == accepted_unanalysed, (
        f"Tools the review can't fully analyse: {sorted(unanalysed)};"
        f" framework_tools_known_findings.yml lists {sorted(accepted_unanalysed)}"
    )
