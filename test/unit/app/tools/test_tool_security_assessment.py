"""Assessments of loaded tools: what listing reads without running the analyser, and the detail review."""

import os
from pathlib import Path
from typing import Any

import pytest

from galaxy.app_unittest_utils.tool_source_support import populate_config
from galaxy.app_unittest_utils.toolbox_support import BaseToolBoxTestCase
from galaxy.tool_util.patches import (
    load_tool_patch_database,
    ToolPatchInfo,
)
from galaxy.tool_util.security import assessment as tool_util_assessment
from galaxy.tool_util.security.refusal import StaticReview
from galaxy.tool_util.unittest_utils import functional_test_tool_path
from galaxy.tool_util.unittest_utils.tool_patches import (
    replace_text_op,
    security_patch,
    write_collection,
)
from galaxy.tools import (
    security_assessment,
    static_findings,
)
from galaxy.tools.cached_toolbox import CachedTool
from galaxy.tools.security_assessment import (
    assess_loaded_tool,
    assess_tool_file,
    DYNAMIC_TOOL,
    iter_loaded_tools,
    NOT_REVIEWED_AT_LOAD,
    review_mode,
)
from galaxy.tools.security_refusal import ToolInputRejected
from galaxy.tools.source_store.factory import _build_default_store
from galaxy.tools.source_store.index import ToolIndexEntry
from galaxy.tools.source_store.populator import populate_store_inline
from galaxy.tools.static_findings import (
    check_static_findings,
    REVIEW_VERSION,
)

IDENTIFIER_TOOL = Path(functional_test_tool_path("identifier_single_unsanitized.xml")).read_text()
ECHO = "echo 'identifier $input1.element_identifier' > 'output1';"
CLEANING = security_patch(
    [
        replace_text_op(
            "command",
            ECHO,
            "#import re\n"
            '#set $clean_identifier = $re.sub(r"[^\\w.-]", "_", str($input1.element_identifier))\n'
            "echo 'identifier $clean_identifier' > 'output1';",
        )
    ],
    "unusual_inputs",
    "Jobs whose input identifier held other characters than letters, digits, '_', '-' and '.' now print them as '_'.",
)
TOOLS_DIR = os.path.dirname(static_findings.__file__)
GALAXY_UPLOAD_TOOL = os.path.join(TOOLS_DIR, "bundled", "data_source", "upload.xml")
TOOL_IDS = ("sec_unsafe", "sec_cleaned")


def _tool_xml(tool_id: str) -> str:
    return IDENTIFIER_TOOL.replace(
        'id="identifier_single_unsanitized" name="identifier_single_unsanitized"', f'id="{tool_id}" name="{tool_id}"'
    )


def _write_tools(directory: Path) -> tuple[Path, Path]:
    """The unsafe test tool twice, one copy patched clean; returns the tool conf and the collection."""
    directory.mkdir(parents=True, exist_ok=True)
    for tool_id in TOOL_IDS:
        (directory / f"{tool_id}.xml").write_text(_tool_xml(tool_id))
    conf = directory / "tool_conf.xml"
    items = "".join(f'<tool file="{tool_id}.xml"/>' for tool_id in TOOL_IDS)
    conf.write_text(f'<toolbox tool_path="{directory}">{items}</toolbox>')
    collection = write_collection(directory / "patches", {"_local/sec_cleaned/1.0.0.yml": CLEANING})
    return conf, collection


def _never(entry, reason):
    raise AssertionError(f"listing materialized {entry.id}")


def _stub(**fields: Any) -> CachedTool:
    entry = ToolIndexEntry(
        **{"id": "t1", "version": "1.0", "name": "T1", "tool_type": "default", "source_hash": "h", **fields}
    )
    return CachedTool(entry, materialize_callback=_never, is_admin_user=lambda u: False)


class Config:
    tool_security_refuse_static_findings = False
    tool_security_review_static_findings = False
    tool_security_refuse_static_findings_severity = "high"

    def __init__(self, refuse: bool = False, report: bool = False) -> None:
        self.tool_security_refuse_static_findings = refuse
        self.tool_security_review_static_findings = report


def _assess(tool: Any, config: Any, toolbox: Any = None, detail: bool = False):
    return assess_loaded_tool(toolbox, tool, config, detail=detail)


class TestLoadedToolAssessment(BaseToolBoxTestCase):
    def _load(self, refuse: bool = False, report: bool = False) -> None:
        self.app.config.tool_security_refuse_static_findings = refuse
        self.app.config.tool_security_review_static_findings = report
        conf, collection = _write_tools(Path(self.test_directory) / "sec_tools")
        self.app.tool_patches = load_tool_patch_database([str(collection)])
        self.config_files.append(str(conf))

    def _assessments(self) -> dict:
        return {
            tool.id: assess_loaded_tool(self.toolbox, tool, self.app.config)
            for tool in iter_loaded_tools(self.toolbox)
            if tool.id in TOOL_IDS
        }

    def test_refusal_mode(self):
        self._load(refuse=True)
        assert review_mode(self.app.config) == "refusing"
        assessments = self._assessments()
        unsafe, cleaned = assessments["sec_unsafe"], assessments["sec_cleaned"]
        assert (unsafe.status, unsafe.refused_rules, unsafe.dispositions["shell-injection"]) == (
            "reviewed",
            ["shell-injection"],
            "refused",
        )
        assert unsafe.review_version == REVIEW_VERSION
        assert unsafe.patches == []
        assert cleaned.status == "reviewed" and "shell-injection" not in cleaned.severities
        assert [state.state for state in cleaned.patches] == ["applied"]
        with pytest.raises(ToolInputRejected):
            check_static_findings(self.toolbox.get_tool("sec_unsafe"), self.app.config)

    def test_report_mode_stores_a_review_and_refuses_nothing(self):
        self._load(report=True)
        assert review_mode(self.app.config) == "reporting"
        unsafe = self._assessments()["sec_unsafe"]
        assert (unsafe.status, unsafe.refused_rules, unsafe.dispositions["shell-injection"]) == (
            "reviewed",
            [],
            "would_refuse",
        )
        tool = self.toolbox.get_tool("sec_unsafe")
        assert tool.static_review is not None
        check_static_findings(tool, self.app.config)

    def test_default_mode_lists_patch_states_only(self):
        self._load()
        assert review_mode(self.app.config) == "off"
        assessments = self._assessments()
        assert {tool_id: a.status for tool_id, a in assessments.items()} == dict.fromkeys(TOOL_IDS, "not_reviewed")
        assert [state.state for state in assessments["sec_cleaned"].patches] == ["applied"]
        assert assessments["sec_unsafe"].dispositions == {}

    def test_listing_never_runs_the_analyser(self):
        self._load(refuse=True)
        tools = [tool for tool in iter_loaded_tools(self.toolbox) if tool.id in TOOL_IDS]
        calls = []
        originals = [(module, module.review_tool_source) for module in (security_assessment, tool_util_assessment)]
        try:
            for module, _ in originals:
                module.review_tool_source = lambda tool_source: calls.append(tool_source)  # type: ignore[assignment]
            for tool in tools:
                assess_loaded_tool(self.toolbox, tool, self.app.config)
        finally:
            for module, original in originals:
                module.review_tool_source = original  # type: ignore[assignment]
        assert calls == []

    def test_detail_reviews_before_and_after_the_patch(self):
        self._load()
        cleaned = assess_loaded_tool(self.toolbox, self.toolbox.get_tool("sec_cleaned"), self.app.config, detail=True)
        assert cleaned.status == "not_reviewed"
        assert cleaned.review is not None and "shell-injection" not in {f.rule for f in cleaned.review.findings}
        assert cleaned.patch_review is not None
        assert "shell-injection" in {f.rule for f in cleaned.patch_review.cleared}
        assert cleaned.patch_review.introduced == []
        unsafe = assess_loaded_tool(self.toolbox, self.toolbox.get_tool("sec_unsafe"), self.app.config, detail=True)
        # Not reviewed at load: the review run now says what refusal would do.
        assert unsafe.dispositions["shell-injection"] == "would_refuse"
        assert NOT_REVIEWED_AT_LOAD in unsafe.notes
        assert unsafe.patch_review is None

    def test_detail_of_a_tool_whose_file_changed_since_it_loaded(self):
        self._load(refuse=True)
        tool = self.toolbox.get_tool("sec_cleaned")
        unchanged = assess_loaded_tool(self.toolbox, tool, self.app.config, detail=True)
        assert unchanged.notes == []
        Path(tool.config_file).write_text(Path(tool.config_file).read_text().replace('name="sec_cleaned"', 'name="x"'))
        changed = assess_loaded_tool(self.toolbox, tool, self.app.config, detail=True)
        assert any("changed since the tool loaded" in note for note in changed.notes)
        assert changed.patch_review is not None

    def test_detail_of_a_tool_whose_file_is_gone(self):
        self._load(refuse=True)
        tool = self.toolbox.get_tool("sec_cleaned")
        os.remove(tool.config_file)
        cleaned = assess_loaded_tool(self.toolbox, tool, self.app.config, detail=True)
        assert cleaned.review is not None
        assert cleaned.patch_review is None
        assert any("is gone" in note for note in cleaned.notes)

    def test_every_version_is_listed(self):
        self._load(refuse=True)
        directory = Path(self.test_directory) / "sec_tools"
        (directory / "sec_unsafe_2.xml").write_text(_tool_xml("sec_unsafe").replace('version="1.0.0"', 'version="2.0"'))
        self._add_config(f'<toolbox tool_path="{directory}"><tool file="sec_unsafe_2.xml"/></toolbox>')
        versions = sorted(tool.version for tool in iter_loaded_tools(self.toolbox) if tool.id == "sec_unsafe")
        assert versions == ["1.0.0", "2.0"]

    def test_assess_tool_file_matches_the_loaded_tool(self):
        self._load(refuse=True)
        for tool_id in TOOL_IDS:
            tool = self.toolbox.get_tool(tool_id)
            loaded = assess_loaded_tool(self.toolbox, tool, self.app.config, detail=True)
            from_file = assess_tool_file(self.app.config, self.app.tool_patches, tool.config_file, detail=True)
            for field in ("status", "severities", "dispositions", "refused_rules", "codes", "patches"):
                assert getattr(from_file, field) == getattr(loaded, field), field
            assert from_file.review == loaded.review
            assert from_file.patch_review == loaded.patch_review


def test_cached_tools_and_their_files_give_the_same_assessment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Converter discovery needs a datatypes registry; this populate covers two tools.
    monkeypatch.setattr("galaxy.tools.source_store.populator._ensure_datatypes_registry", lambda config: None)
    conf, collection = _write_tools(tmp_path / "tools")
    config = populate_config(tmp_path, conf)
    config.tool_patch_paths = [str(collection)]
    config.tool_security_refuse_static_findings = True
    populate_store_inline(config, pattern="sec_")
    index = _build_default_store(config).load_index()
    assert index is not None
    db = load_tool_patch_database([str(collection)])
    for tool_id in TOOL_IDS:
        entry = index.entries[tool_id]
        cached = assess_loaded_tool(
            None, CachedTool(entry, materialize_callback=_never, is_admin_user=lambda u: False), config  # type: ignore[arg-type]
        )
        eager = assess_tool_file(config, db, entry.source_path or "")
        assert cached.model_dump(exclude={"panel_section_id", "panel_section_name"}) == eager.model_dump(
            exclude={"panel_section_id", "panel_section_name"}
        )


PATCHED = ToolPatchInfo.model_validate(
    {
        "states": [
            {
                "state": "applied",
                "kind": "security",
                "key": "_local/upload1/1.1.7",
                "collection": {"name": "c", "version": "1"},
                "path": "patches/_local/upload1/1.1.7.yml",
                "digest": "d" * 64,
            }
        ]
    }
)


@pytest.mark.parametrize(
    "fields, exclusion",
    [
        ({"source_path": GALAXY_UPLOAD_TOOL}, "it is one of Galaxy's own tools"),
        # A tool patch that applies makes it another tool than the one Galaxy ships.
        ({"source_path": GALAXY_UPLOAD_TOOL, "patch": PATCHED}, None),
        ({"tool_type": "interactive"}, "it is an interactive tool"),
        ({"tool_type": "cwl"}, "it is a CWL tool"),
        ({"source_path": "/tools/t1.xml"}, None),
    ],
    ids=["own_tool", "own_tool_patched", "interactive", "cwl", "other"],
)
def test_exclusions(fields: dict, exclusion: str | None) -> None:
    result = _assess(_stub(**fields), Config(refuse=True))
    assert result.exclusion == exclusion
    assert result.status == ("excluded" if exclusion else "not_reviewed")


def test_a_stored_review_is_read_off_the_index_entry() -> None:
    review = StaticReview(
        severities={"shell-injection": "high"}, codes=["uncheckable-rewrites"], version=REVIEW_VERSION
    )
    result = _assess(_stub(static_review=review, source_path=GALAXY_UPLOAD_TOOL), Config(refuse=True))
    # A stored review means the reviews did not leave the tool out: no exclusion is computed.
    assert (result.status, result.exclusion, result.refused_rules) == ("reviewed", None, ["shell-injection"])
    assert result.codes == ["uncheckable-rewrites"]


def test_a_stored_review_counts_only_while_tools_are_reviewed_at_load() -> None:
    # A read-only store built with reviews, on a server that reviews nothing: the materialized tool drops it.
    review = StaticReview(severities={"shell-injection": "high"}, version=REVIEW_VERSION)
    result = _assess(_stub(static_review=review), Config())
    assert (result.status, result.dispositions) == ("not_reviewed", {})
    assert _assess(_stub(static_review=review), Config(report=True)).status == "reviewed"


def test_a_stored_review_of_another_version_is_not_current() -> None:
    review = StaticReview(severities={"shell-injection": "high"}, version="0.0")
    result = _assess(_stub(static_review=review), Config(refuse=True))
    assert result.status == "not_reviewed" and result.dispositions == {}
    assert result.notes == ["Its stored review is from Galaxy 0.0: it is reviewed again when it next loads."]


def test_a_failed_review() -> None:
    result = _assess(_stub(static_review=StaticReview(error="RecursionError", version=REVIEW_VERSION)), Config(True))
    assert (result.status, result.error, result.dispositions) == ("review_failed", "RecursionError", {})


def test_dynamic_tools_are_left_out() -> None:
    class DynamicTool:
        id = name = "dyn"
        version = "1.0"
        guid = None
        tool_type = "default"
        config_file = None
        patch = None
        static_review = None
        dynamic_tool = object()

        def get_panel_section(self):
            return (None, None)

    assert _assess(DynamicTool(), Config(refuse=True)).exclusion == DYNAMIC_TOOL


def test_identity_of_a_shed_tool() -> None:
    result = _assess(
        _stub(
            id="toolshed.example.org/repos/owner/repo/t1/1.0",
            tool_shed="toolshed.example.org",
            repository_owner="owner",
            repository_name="repo",
            changeset_revision="abc",
            panel_section_id="sec",
            panel_section_name="Section",
            source_path="/shed/t1.xml",
        ),
        Config(),
    )
    assert result.guid == "toolshed.example.org/repos/owner/repo/t1/1.0"
    assert result.tool_shed_repository is not None
    assert result.tool_shed_repository.model_dump() == {
        "tool_shed": "toolshed.example.org",
        "owner": "owner",
        "name": "repo",
        "changeset_revision": "abc",
    }
    assert (result.panel_section_id, result.panel_section_name, result.config_file) == (
        "sec",
        "Section",
        "/shed/t1.xml",
    )
