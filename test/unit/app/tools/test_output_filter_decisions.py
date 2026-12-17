"""Whether output filters keep, drop, or leave to runtime an output, given the inputs only known at runtime."""

from typing import Any

import pytest

from galaxy.app_unittest_utils import tools_support
from galaxy.tool_util.unittest_utils import functional_test_tool_path
from galaxy.tools.execution_helpers import (
    decide_output,
    filter_output,
    OutputFilterDecision,
)
from galaxy.util.unittest import TestCase

KEEP = OutputFilterDecision.KEEP
DROP = OutputFilterDecision.DROP
RUNTIME = OutputFilterDecision.RUNTIME

FILTER_TOOL = """<tool id="filter_decisions" name="filter_decisions" version="1.0">
    <command>true</command>
    <inputs>
        <param name="flag" type="boolean" checked="false" />
        <param name="export" type="boolean" checked="false" />
        <param name="sel" type="select">
            <option value="yes">yes</option>
            <option value="no">no</option>
        </param>
        <param name="input" type="data" format="txt" optional="true" />
        <section name="sect">
            <param name="inner" type="text" value="a" />
        </section>
        <conditional name="cond">
            <param name="mode" type="select">
                <option value="a">a</option>
                <option value="b">b</option>
            </param>
            <when value="a">
                <param name="a_value" type="text" value="x" />
            </when>
            <when value="b">
                <param name="b_value" type="text" value="y" />
            </when>
        </conditional>
        <repeat name="rep" title="rep">
            <param name="item" type="text" value="" />
        </repeat>
    </inputs>
    <outputs>
        <data name="out" format="txt">
            <filter>FILTER</filter>
        </data>
    </outputs>
</tool>
"""

STATE: dict[str, Any] = {
    "flag": False,
    "export": False,
    "sel": "no",
    "input": None,
    "sect": {"inner": "a"},
    "cond": {"mode": "a", "a_value": "x", "__current_case__": 0},
    "rep": [{"item": "keep"}, {"item": "other"}],
}


class TestOutputFilterDecisions(TestCase, tools_support.UsesTools):
    def setUp(self):
        self.setup_app()

    def tearDown(self):
        self.tear_down_app()

    def _decide(self, filter_text: str, unknown_inputs=frozenset(), state=None, extra_filter: str | None = None):
        contents = FILTER_TOOL.replace("FILTER", filter_text.replace("<", "&lt;"))
        if extra_filter:
            contents = contents.replace("</filter>", f"</filter>\n            <filter>{extra_filter}</filter>", 1)
        tool = self._init_tool(contents, tool_id="filter_decisions")
        return decide_output(tool, tool.outputs["out"], state or STATE, frozenset(unknown_inputs))

    @pytest.mark.parametrize(
        "filter_text, decision",
        [
            ("flag", DROP),
            ("flag is True", DROP),
            ("not flag", KEEP),
            ("sel == 'no'", KEEP),
            ("sect['inner'] == 'a'", KEEP),
            ("cond['a_value'] == 'x'", KEEP),
            ("any(r['item'] == 'keep' for r in rep)", KEEP),
            ("undefined_name", KEEP),  # a failing filter keeps the output
        ],
    )
    def test_known_values_decide(self, filter_text, decision):
        assert self._decide(filter_text) is decision

    @pytest.mark.parametrize(
        "filter_text",
        ["flag", "flag is True", "flag == True", "not flag", "flag is not None", "bool(flag)", "str(flag)"],
    )
    def test_reading_an_unknown_value_depends_on_runtime(self, filter_text):
        assert self._decide(filter_text, {"flag"}) is RUNTIME

    def test_unknown_dataset_depends_on_runtime(self):
        assert self._decide("input.ext == 'txt'", {"input"}) is RUNTIME
        assert self._decide("input is None", {"input"}) is RUNTIME

    def test_absent_dataset_is_known(self):
        # A filter on an unconnected dataset fails, which keeps the output, or reads None.
        assert self._decide("input.ext == 'txt'") is KEEP
        assert self._decide("input is not None") is DROP

    def test_short_circuit_on_known_value_drops(self):
        assert self._decide("export and flag", {"flag"}) is DROP

    def test_short_circuit_reads_unknown_value_first(self):
        assert self._decide("flag and export", {"flag"}) is RUNTIME

    def test_known_values_are_read_alongside_unknown_ones(self):
        assert self._decide("sel == 'no'", {"flag"}) is KEEP
        assert self._decide("sel == 'yes'", {"flag"}) is DROP

    def test_nested_unknown_values(self):
        assert self._decide("sect['inner'] == 'a'", {"sect|inner"}) is RUNTIME
        assert self._decide("sect.get('inner') == 'a'", {"sect|inner"}) is RUNTIME
        assert self._decide("cond['a_value'] == 'x'", {"cond|a_value"}) is RUNTIME
        assert self._decide("rep[1]['item'] == 'other'", {"rep_1|item"}) is RUNTIME
        assert self._decide("rep[0]['item'] == 'keep'", {"rep_1|item"}) is KEEP

    def test_unknown_conditional_selector_hides_the_case(self):
        # The case that is selected at runtime may not have the inputs the state holds.
        assert self._decide("cond['mode'] == 'a'", {"cond|mode"}) is RUNTIME
        assert self._decide("cond['a_value'] == 'x'", {"cond|mode"}) is RUNTIME

    @pytest.mark.parametrize(
        "filter_text",
        [
            "'b_value' in cond and cond['b_value'] == 'y'",
            "len(cond) > 2",
            "list(cond.values()) == []",
            "'a_value' not in cond",
            "bool(cond)",
        ],
    )
    def test_conditional_with_unknown_selector_cannot_be_inspected(self, filter_text):
        assert self._decide(filter_text, {"cond|mode"}) is RUNTIME

    @pytest.mark.parametrize(
        "filter_text",
        [
            "list(rep[1].values())[0] is not None",
            "dict(rep[1].items())['item'] == 'other'",
            "rep[1].copy().get('item') == 'other'",
        ],
    )
    def test_unknown_value_is_not_exposed_through_values(self, filter_text):
        assert self._decide(filter_text, {"rep_1|item"}) is RUNTIME

    def test_keys_of_a_state_with_unknown_values_are_known(self):
        assert self._decide("'item' in rep[1] and len(rep[1]) == 1", {"rep_1|item"}) is KEEP

    def test_any_dropping_filter_drops(self):
        assert self._decide("flag", {"flag"}, extra_filter="sel == 'yes'") is DROP
        assert self._decide("sel == 'yes'", {"flag"}, extra_filter="flag") is DROP

    def test_runtime_unless_a_filter_drops(self):
        assert self._decide("flag", {"flag"}, extra_filter="sel == 'no'") is RUNTIME

    def test_filter_output_evaluates_with_known_values(self):
        tool = self._init_tool_for_path(functional_test_tool_path("output_filter.xml"))
        state = {"produce_out_1": True, "filter_text_1": "bar", "repeat": []}
        assert not filter_output(tool, tool.outputs["out_1"], state)
        assert filter_output(tool, tool.outputs["out_2"], state)
