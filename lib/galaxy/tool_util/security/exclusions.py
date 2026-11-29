"""Reviewed exclusions: findings of the review that a reviewer judged to be false positives, for one tool version.

An exclusions file lists entries::

    exclusions:
      - tool_id: axt_to_fasta
        version: "1.0.0"
        match: {rule: option-injection, location: command, expr: "$dbkey_1"}
        reason: >-
          Positional argument to the tool's own script, which parses no options.
        reviewers:
          - {human: jmchilton, model: "Opus 5.5 High Effort"}

An entry names a tool by id and version, the way Galaxy and the tool patch database name it, and matches
every finding of that tool version whose ``rule``, ``location`` and ``expr`` are those of ``match``,
exactly. Only vulnerability findings whose values cannot close quotes can be excluded (:func:`excludable`). :func:`apply_exclusions` moves the findings an entry matches from ``Report.findings`` to
``Report.excluded``, with the entry's reason and reviewers: the checks of jobs no longer act on them, and
every output of the report still shows them.

Galaxy ships :data:`STOCK_EXCLUSIONS_PATH` for its own tools and applies it to the review of each of them.
``reviewers`` is optional and only tracks who signed off on an entry (a GitHub login, and the model they ran
to review it): Galaxy honours every valid entry, with or without reviewers.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import (
    Dict,
    Iterable,
    List,
    Optional,
    Tuple,
)

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    model_validator,
    StringConstraints,
)
from typing_extensions import Annotated

from galaxy.util import (
    galaxy_root_path,
    in_directory,
)
from .report import (
    ExcludedFinding,
    Finding,
    Report,
    VULNERABILITY,
)

STOCK_EXCLUSIONS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stock_exclusions.yml")
# Where Galaxy's own tools are, the ones the stock file is for: the tools of its sample tool conf, its own tools
# and the datatype converters.
_GALAXY_LIB = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STOCK_TOOL_DIRECTORIES = (
    os.path.join(str(galaxy_root_path), "tools"),
    os.path.join(_GALAXY_LIB, "tools"),
    os.path.join(_GALAXY_LIB, "datatypes"),
)

# A string with something in it besides whitespace; YAML numbers (an unquoted version such as 1.0) are refused.
Text = Annotated[str, StringConstraints(strict=True, pattern=r"\S")]
# A name compared exactly: no whitespace around it, which would never match.
Name = Annotated[str, StringConstraints(strict=True, pattern=r"^\S(.*\S)?$")]
MatchKey = Tuple[str, str, str]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Match(_Model):
    """The fields of the findings an exclusion matches, compared exactly with those of :class:`report.Finding`."""

    rule: Name
    location: Name
    expr: Name

    @property
    def key(self) -> MatchKey:
        return (self.rule, self.location, self.expr)


class Reviewer(_Model):
    """A person who signed off on an entry, and the model (and effort) they ran to review it, if any."""

    # A GitHub login.
    human: Name
    # Such as "Opus 5.5 High Effort".
    model: Optional[Text] = None


class Exclusion(_Model):
    tool_id: Name
    version: Name
    match: Match
    # Why the findings are false positives: what the reviewer checked.
    reason: Text
    # Who signed off on the entry, for tracking only: nothing depends on it.
    reviewers: List[Reviewer] = []

    def excluded(self, finding: Finding) -> ExcludedFinding:
        reviewers = tuple((r.human, r.model) for r in self.reviewers)
        return ExcludedFinding(finding=finding, reason=self.reason.strip(), reviewers=reviewers)


class Exclusions(_Model):
    exclusions: List[Exclusion]

    @model_validator(mode="after")
    def _once_each(self) -> Exclusions:
        seen = set()
        for entry in self.exclusions:
            key = (entry.tool_id, entry.version, *entry.match.key)
            if key in seen:
                raise ValueError(f"listed twice: {entry.tool_id} {entry.version} {entry.match.key}")
            seen.add(key)
        return self

    def for_tool(self, tool_id: str, version: str) -> Dict[MatchKey, Exclusion]:
        """The entries of a tool version, by the fields they match."""
        return {e.match.key: e for e in self.exclusions if e.tool_id == tool_id and e.version == version}


def load_exclusions(path: str) -> Exclusions:
    """Read and validate an exclusions file; a file that does not validate raises ``ValueError`` naming it."""
    with open(path) as f:
        data = yaml.safe_load(f)
    try:
        return Exclusions.model_validate(data)
    except ValueError as e:
        raise ValueError(f"{path} is not a valid exclusions file: {e}") from e


def stock_tool_path(path: str) -> bool:
    """Whether a tool file is one of Galaxy's own tools, in a directory of :data:`STOCK_TOOL_DIRECTORIES`."""
    real = os.path.realpath(path)
    return any(in_directory(real, os.path.realpath(directory)) for directory in STOCK_TOOL_DIRECTORIES)


@lru_cache(maxsize=1)
def stock_exclusions() -> Exclusions:
    """The exclusions Galaxy ships for its own tools."""
    return load_exclusions(STOCK_EXCLUSIONS_PATH)


def excludable(finding: Finding) -> bool:
    """Whether an exclusion can take ``finding`` out of the checks without changing the checks of other values.

    Only a vulnerability finding whose values cannot close quotes, and which does not depend on another value's
    closing quote. A quote one value closes flips the quoting of every other value its template writes, and the
    review does not tell which places of a value its finding is about. A capability finding (code the template runs,
    reflection, the sanitizer turned off) changes how the review reads the whole tool.
    """
    return finding.kind == VULNERABILITY and not finding.closes and not finding.needs_closer


def apply_exclusions(
    report: Report,
    exclusions: Iterable[Exclusions],
    tool_id: str | None = None,
    version: str | None = None,
) -> None:
    """Move the findings of ``report`` that an entry for the tool matches to ``report.excluded``.

    The tool is ``tool_id`` and ``version``, by default those of the report; Galaxy passes its id for the
    tool, which for a Tool Shed tool is the full guid. Where several files have an entry for one finding,
    the first file's counts. Only :func:`excludable` findings move, and only the findings: what the review found
    about each template as a whole (``writes``, ``closers``, ``reads``, ``rewrites``, ``unchecked_locations``)
    stays as it was. An entry that matches a finding that is not excludable leaves it where it is.
    """
    tool_id = report.tool_id if tool_id is None else tool_id
    version = report.tool_version if version is None else version
    if tool_id is None or version is None:
        return
    entries: Dict[MatchKey, Exclusion] = {}
    for each in exclusions:
        for key, entry in each.for_tool(tool_id, version).items():
            entries.setdefault(key, entry)
    if not entries:
        return
    kept = []
    for finding in report.findings:
        matched = entries.get((finding.rule, finding.location, finding.expr)) if finding.expr else None
        if matched is None or not excludable(finding):
            kept.append(finding)
        else:
            report.excluded.append(matched.excluded(finding))
    report.findings = kept
