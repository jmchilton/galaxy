from pathlib import Path
from typing import Any

import yaml

from galaxy.tool_util.patches.collection import PatchCollection
from galaxy.tool_util.unittest_utils.tool_patches import (
    replace_text_op,
    security_patch,
    UPSTREAM,
    write_collection,
)
from galaxy.webapps.galaxy.services.tool_security import (
    ToolPatchFileView,
    ToolSecurityService,
)

REL = "patches/_local/probe/1.0.yml"
OP = replace_text_op("command", "echo $x", "echo '$x'")
ADVISORY = {"fixed_in": "1.1", "vulnerable": True, "action": "upgrade", "code": "partial_fix", "reason": "r"}
CODES = {
    "partial_fix": {"level": "must_fix", "actions": ["upgrade"], "message": "Upgrade to {fixed_in}."},
    "review_finding": {"level": "consider", "actions": ["info"], "message": "The review keeps findings."},
}


def file_view(tmp_path: Path, doc: Any) -> ToolPatchFileView:
    root = write_collection(tmp_path / "c", {REL.removeprefix("patches/"): doc}, codes=CODES)
    return ToolSecurityService._file_view(PatchCollection(str(root)), REL, ["probe 1.0"])


def test_file_view_of_an_upstream_fix(tmp_path: Path) -> None:
    view = file_view(tmp_path, security_patch([OP], "unusual_inputs", "Jobs quote x.", advisory=ADVISORY))
    assert (view.error, view.kind, view.collection_fix, view.tools) == (None, "security", False, ["probe 1.0"])
    assert [u.repo for u in view.upstream] == [UPSTREAM["repo"]]
    assert view.advisory is not None and view.advisory.code == "partial_fix"
    assert [(op.op, op.selector) for op in view.ops] == [("replace_text", "command")]


def test_file_view_of_a_collection_fix(tmp_path: Path) -> None:
    doc = security_patch([OP], "unusual_inputs", "Jobs quote x.", upstream=[], authoring="hand", collection_fix=True)
    view = file_view(tmp_path, doc)
    assert (view.error, view.collection_fix, view.review_finding, view.upstream, view.advisory) == (
        None,
        True,
        False,
        [],
        None,
    )


REVIEW_FINDING_ADVISORY = {
    "fixed_in": "none",
    "vulnerable": True,
    "action": "info",
    "code": "review_finding",
    "reason": "r",
}


def test_file_view_of_a_review_finding_advisory(tmp_path: Path) -> None:
    doc = {
        "format_version": 1,
        "kind": "security",
        "review_finding": True,
        "upstream": [],
        "advisory": REVIEW_FINDING_ADVISORY,
    }
    view = file_view(tmp_path, doc)
    assert (view.error, view.review_finding, view.collection_fix, view.upstream, view.ops) == (
        None,
        True,
        False,
        [],
        [],
    )
    assert view.advisory is not None and view.advisory.fixed_in == "none"


def test_file_view_of_a_collection_fix_with_a_review_finding_advisory(tmp_path: Path) -> None:
    doc = security_patch(
        [OP],
        "unusual_inputs",
        "Jobs quote x.",
        upstream=[],
        authoring="hand",
        collection_fix=True,
        review_finding=True,
        advisory=REVIEW_FINDING_ADVISORY,
    )
    view = file_view(tmp_path, doc)
    assert (view.error, view.collection_fix, view.review_finding, view.upstream) == (None, True, True, [])
    assert view.advisory is not None and len(view.ops) == 1


def test_file_view_of_an_invalid_file(tmp_path: Path) -> None:
    doc = security_patch([OP], "unusual_inputs", "Jobs quote x.", upstream=[], advisory=ADVISORY)
    view = file_view(tmp_path, doc)
    assert view.error is not None and view.kind is None and view.ops == []
    assert yaml.safe_load(view.raw)["advisory"] == ADVISORY
