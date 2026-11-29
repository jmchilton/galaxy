"""The tool security admin API, over eager and cached toolboxes, refusing and in report mode."""

from pathlib import Path

from galaxy.tool_util.unittest_utils import functional_test_tool_path
from galaxy.tool_util.unittest_utils.tool_patches import (
    replace_text_op,
    security_patch,
    write_collection,
)
from galaxy_test.driver import integration_util

IDENTIFIER_TOOL = Path(functional_test_tool_path("identifier_single_unsanitized.xml")).read_text()
ECHO = "echo 'identifier $input1.element_identifier' > 'output1';"
DOC = "Jobs whose input identifier held other characters than letters, digits, '_', '-' and '.' now print them as '_'."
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
    DOC,
)
MISMATCHED = security_patch(
    [replace_text_op("command", "text the tool does not have", "other text")], "unusual_inputs", DOC
)
# A sanitizer that lets `;` through: nested-interpreter is high, and medium once the patch takes `;` out.
AWK_TOOL = """<tool id="sec_lowered" name="sec_lowered" version="1.0">
    <command><![CDATA[awk 'BEGIN { print $x }' > '$out']]></command>
    <inputs>
        <param name="x" type="text" value="a">
            <sanitizer invalid_char=""><valid initial="string.letters"><add value=";"/></valid></sanitizer>
        </param>
    </inputs>
    <outputs><data name="out" format="txt"/></outputs>
</tool>
"""
LOWERING = security_patch(
    [
        {
            "replace_element": {
                "path": "inputs/param[@name='x']/sanitizer/valid/add",
                "old": '<add value=";"/>',
                "new": '<add value="/"/>',
                "occurrences": 1,
            }
        }
    ],
    "ordinary_inputs",
    "Jobs whose value of x held ';' now run without it.",
)
IDENTIFIER_TOOLS = ("sec_unsafe", "sec_cleaned", "sec_mismatch")
CLEANED_FILE = "patches/_local/sec_cleaned/1.0.0.yml"
COLLECTION = "test-patches"
ENDPOINTS = (
    ("admin/tool_security", {}),
    ("admin/tool_security/tools", {}),
    ("admin/tool_security/tool", {"tool_id": "sec_unsafe"}),
    ("admin/tool_patches/file", {"collection": COLLECTION, "path": CLEANED_FILE}),
)


class BaseToolSecurityAdminApi(integration_util.IntegrationTestCase):
    refuse = True

    @classmethod
    def handle_galaxy_config_kwds(cls, config) -> None:
        super().handle_galaxy_config_kwds(config)
        tool_dir = Path(cls.temp_config_dir("tool_security_admin_api"))
        tool_dir.mkdir(parents=True, exist_ok=True)
        for tool_id in IDENTIFIER_TOOLS:
            (tool_dir / f"{tool_id}.xml").write_text(
                IDENTIFIER_TOOL.replace(
                    'id="identifier_single_unsanitized" name="identifier_single_unsanitized"',
                    f'id="{tool_id}" name="{tool_id}"',
                )
            )
        (tool_dir / "sec_lowered.xml").write_text(AWK_TOOL)
        tools = "".join(f'<tool file="{tool_id}.xml"/>' for tool_id in (*IDENTIFIER_TOOLS, "sec_lowered"))
        conf = tool_dir / "tool_conf.xml"
        conf.write_text(f'<toolbox tool_path="{tool_dir}">{tools}</toolbox>')
        collection = write_collection(
            tool_dir / "patches",
            {
                "_local/sec_cleaned/1.0.0.yml": CLEANING,
                "_local/sec_mismatch/1.0.0.yml": MISMATCHED,
                "_local/sec_lowered/1.0.yml": LOWERING,
                # Matches no loaded tool: the API never serves it.
                "_local/not_loaded/1.0.yml": CLEANING,
            },
            name=COLLECTION,
        )
        config["tool_config_file"] = f"{config['tool_config_file']},{conf}"
        config["tool_patch_paths"] = [str(collection)]
        config["tool_security_refuse_static_findings"] = cls.refuse
        config["tool_security_review_static_findings"] = not cls.refuse
        config["tool_security_refuse_static_findings_severity"] = "medium"

    def _admin_get(self, api_path: str, **params) -> dict:
        response = self._get(api_path, data=params, admin=True)
        self._assert_status_code_is(response, 200)
        return response.json()

    def _tools(self, **params) -> dict[str, dict]:
        params.setdefault("q", "sec_")
        return {a["tool_id"]: a for a in self._admin_get("admin/tool_security/tools", **params)}

    def test_admin_only(self):
        for path, params in ENDPOINTS:
            self._assert_status_code_is(self._get(path, data=params), 403)
            with self._different_user(anon=True):
                self._assert_status_code_is(self._get(path, data=params), 403)
            self._assert_status_code_is(self._get(path, data=params, admin=True), 200)

    def test_overview(self):
        overview = self._admin_get("admin/tool_security")
        assert overview["mode"] == ("refusing" if self.refuse else "reporting")
        assert overview["severity"] == "medium"
        (collection,) = overview["tool_patches"]["collections"]
        assert (collection["name"], collection["patch_files"], collection["matched_files"]) == (COLLECTION, 4, 3)
        summary = overview["summary"]
        assert summary["tools"] >= 4
        disposition = "refused" if self.refuse else "would_refuse"
        assert summary["by_disposition"][disposition] >= 2
        assert summary["with_outstanding_advisories"] >= 1
        assert summary["patch_states"]["applied"] >= 2
        assert {"shell-injection", "capability-api-key"} <= {rule["rule"] for rule in overview["rules"]}
        assert "uncheckable-rewrites" in {code["code"] for code in overview["codes"]}
        assert overview["severities"][0] == "critical"
        assert overview["assessment_format_version"] == 1
        # The catalogs without the pass over every tool, as a tool's page asks for them.
        catalogs = self._admin_get("admin/tool_security", summary=False)
        assert catalogs["summary"] is None
        assert catalogs["rules"] == overview["rules"] and catalogs["tool_patches"] == overview["tool_patches"]

    def test_list_statuses_and_dispositions(self):
        tools = self._tools()
        assert set(tools) == {*IDENTIFIER_TOOLS, "sec_lowered"}
        assert {a["status"] for a in tools.values()} == {"reviewed"}
        over = "refused" if self.refuse else "would_refuse"
        unsafe, cleaned, mismatch, lowered = (tools[t] for t in (*IDENTIFIER_TOOLS, "sec_lowered"))
        assert unsafe["dispositions"]["shell-injection"] == over
        assert unsafe["refused_rules"] == (["shell-injection"] if self.refuse else [])
        assert unsafe["patches"] == []
        assert "shell-injection" not in cleaned["severities"]
        assert [s["state"] for s in cleaned["patches"]] == ["applied"]
        assert mismatch["dispositions"]["shell-injection"] == over
        assert [s["state"] for s in mismatch["advisories_outstanding"]] == ["mismatch"]
        # A patch that lowered a finding leaves it outstanding at its new severity.
        assert (lowered["severities"]["nested-interpreter"], lowered["dispositions"]["nested-interpreter"]) == (
            "medium",
            over,
        )
        # Listing runs no review.
        assert all(a["review"] is None and a["patch_review"] is None for a in tools.values())

    def test_list_filters(self):
        over = "refused" if self.refuse else "would_refuse"
        assert set(self._tools(disposition=over, kind="vulnerability")) == {"sec_unsafe", "sec_mismatch", "sec_lowered"}
        assert set(self._tools(min_severity="high")) == {"sec_unsafe", "sec_mismatch"}
        assert set(self._tools(patched="applied")) == {"sec_cleaned", "sec_lowered"}
        assert set(self._tools(patched="mismatch")) == {"sec_mismatch"}
        assert set(self._tools(patched="none")) == {"sec_unsafe"}
        assert set(self._tools(advisories=True)) == {"sec_mismatch"}
        assert set(self._tools(q="SEC_LOW")) == {"sec_lowered"}
        assert self._tools(status="excluded") == {}
        response = self._get("admin/tool_security/tools", data={"min_severity": "severe"}, admin=True)
        self._assert_status_code_is(response, 400)
        assert "min_severity" in response.json()["err_msg"]

    def test_detail_reviews_before_and_after(self):
        unsafe = self._admin_get("admin/tool_security/tool", tool_id="sec_unsafe")
        (shell,) = [f for f in unsafe["review"]["findings"] if f["rule"] == "shell-injection"]
        assert shell["severity"] == "high" and shell["params"] == ["input1"]
        assert unsafe["patch_review"] is None
        cleaned = self._admin_get("admin/tool_security/tool", tool_id="sec_cleaned", tool_version="1.0.0")
        assert "shell-injection" in {f["rule"] for f in cleaned["patch_review"]["cleared"]}
        assert cleaned["patch_review"]["introduced"] == []
        assert "shell-injection" in {f["rule"] for f in cleaned["patch_review"]["before"]["findings"]}
        assert "shell-injection" not in {f["rule"] for f in cleaned["review"]["findings"]}
        # The tool file is as it loaded: the review before the patches compares like with like.
        assert cleaned["notes"] == []
        lowered = self._admin_get("admin/tool_security/tool", tool_id="sec_lowered")
        # Lowered, not cleared.
        assert "nested-interpreter" not in {f["rule"] for f in lowered["patch_review"]["cleared"]}
        for params in ({"tool_id": "sec_unknown"}, {"tool_id": "sec_unsafe", "tool_version": "9.9"}):
            self._assert_status_code_is(self._get("admin/tool_security/tool", data=params, admin=True), 404)

    def test_patch_file_view(self):
        view = self._admin_get("admin/tool_patches/file", collection=COLLECTION, path=CLEANED_FILE)
        assert (view["kind"], view["reproducibility"], view["error"]) == ("security", "unusual_inputs", None)
        assert view["tools"] == ["sec_cleaned 1.0.0"]
        (op,) = view["ops"]
        assert (op["op"], op["kind"], op["selector"]) == ("replace_text", "security", "command")
        assert "clean_identifier" in op["new"] and "clean_identifier" in view["raw"]
        assert view["upstream"][0]["repo"] == "galaxyproject/tools-iuc"
        assert (view["collection_fix"], view["review_finding"]) == (False, False)
        for collection, path in (
            (COLLECTION, "patches/_local/not_loaded/1.0.yml"),
            (COLLECTION, "collection.yml"),
            (COLLECTION, "patches/_local/sec_cleaned/../../../collection.yml"),
            ("other", CLEANED_FILE),
        ):
            response = self._get("admin/tool_patches/file", data={"collection": collection, "path": path}, admin=True)
            self._assert_status_code_is(response, 404)


class TestToolSecurityAdminApiRefusing(BaseToolSecurityAdminApi):
    pass


class TestToolSecurityAdminApiRefusingCachedToolbox(BaseToolSecurityAdminApi):
    @classmethod
    def handle_galaxy_config_kwds(cls, config) -> None:
        super().handle_galaxy_config_kwds(config)
        config["use_cached_toolbox"] = True


class TestToolSecurityAdminApiReporting(BaseToolSecurityAdminApi):
    refuse = False


class TestToolSecurityAdminApiReportingCachedToolbox(BaseToolSecurityAdminApi):
    refuse = False

    @classmethod
    def handle_galaxy_config_kwds(cls, config) -> None:
        super().handle_galaxy_config_kwds(config)
        config["use_cached_toolbox"] = True
