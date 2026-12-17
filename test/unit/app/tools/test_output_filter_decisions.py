"""Whether output filters keep, drop, or leave to runtime an output, given the inputs only known at runtime."""

from typing import Any
from unittest import mock
from xml.sax.saxutils import escape

import pytest

from galaxy.app_unittest_utils import tools_support
from galaxy.tools import execution_helpers
from galaxy.tools.execution_helpers import (
    decide_output,
    decide_outputs,
    OutputFilterDecision,
    tool_has_output_filters,
)
from galaxy.tools.output_planning import fixed_output_format
from galaxy.util.unittest import TestCase
from galaxy.workflow.modules import (
    output_filter_state,
    step_parameter_defaults,
)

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
            FILTERS
        </data>
    </outputs>
</tool>
"""

OUTPUTS_TOOL = """<tool id="fixed_formats" name="fixed_formats" version="1.0">
    <command>true</command>
    <inputs>
        <param name="flag" type="boolean" checked="false" />
        <param name="input" type="data" format="txt" />
    </inputs>
    <outputs>
        OUTPUTS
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

RUNTIME_VALUE = {"__class__": "RuntimeValue"}


class TestOutputFilterDecisions(TestCase, tools_support.UsesTools):
    def setUp(self):
        self.setup_app()

    def tearDown(self):
        self.tear_down_app()

    def _tool(self, *filters: str):
        filter_elements = "\n".join(f"<filter>{escape(filter_text)}</filter>" for filter_text in filters)
        return self._init_tool(FILTER_TOOL.replace("FILTERS", filter_elements), tool_id="filter_decisions")

    def _decide(self, *filters: str, unknown_inputs=frozenset(), declared_extensions=None) -> OutputFilterDecision:
        tool = self._tool(*filters)
        return decide_output(tool, tool.outputs["out"], STATE, frozenset(unknown_inputs), declared_extensions)

    def _decide_for_step_with_defaults(
        self, filter_text: str, state_inputs: dict[str, Any], step_defaults: dict[str, Any], connected=frozenset()
    ) -> OutputFilterDecision:
        """Decide as a saved workflow step with raw input defaults ``step_defaults`` and inputs ``connected`` does."""
        tool = self._tool(filter_text)
        given_at_runtime = set(connected) | step_defaults.keys()
        parameter_defaults = step_parameter_defaults(tool.inputs, state_inputs, step_defaults, connected, self.app)
        filter_state = output_filter_state(tool.inputs, state_inputs, given_at_runtime, parameter_defaults)
        return decide_output(tool, tool.outputs["out"], filter_state.state, filter_state.unknown_inputs)

    def _decide_for_step(
        self, filter_text: str, state_inputs: dict[str, Any], given_at_runtime
    ) -> OutputFilterDecision:
        """Decide as a workflow step whose state is ``state_inputs`` and given ``given_at_runtime`` does."""
        tool = self._tool(filter_text)
        filter_state = output_filter_state(tool.inputs, state_inputs, given_at_runtime)
        return decide_output(tool, tool.outputs["out"], filter_state.state, filter_state.unknown_inputs)

    @pytest.mark.parametrize(
        "filter_text",
        ["flag", "flag is True", "flag == True", "not flag", "flag is not None", "bool(flag)", "str(flag)"],
    )
    def test_reading_an_unknown_value_depends_on_runtime(self, filter_text):
        assert self._decide(filter_text, unknown_inputs={"flag"}) is RUNTIME

    def test_unknown_dataset_depends_on_runtime(self):
        assert self._decide("input.ext == 'txt'", unknown_inputs={"input"}) is RUNTIME
        assert self._decide("input is None", unknown_inputs={"input"}) is RUNTIME

    @pytest.mark.parametrize(
        "filter_text, decision",
        [
            ("sel == 'no'", KEEP),
            ("sel == 'yes'", DROP),
            ("input is not None", DROP),
            ("sect['inner'] == 'a'", KEEP),
            ("cond['a_value'] == 'x'", KEEP),
            ("any(r['item'] == 'keep' for r in rep)", KEEP),
            ("undefined_name", KEEP),  # a failing filter keeps the output
        ],
    )
    def test_known_values_are_read_alongside_unknown_ones(self, filter_text, decision):
        assert self._decide(filter_text, unknown_inputs={"flag"}) is decision

    def test_short_circuit_on_known_value_drops(self):
        assert self._decide("export and flag", unknown_inputs={"flag"}) is DROP

    def test_short_circuit_reads_unknown_value_first(self):
        assert self._decide("flag and export", unknown_inputs={"flag"}) is RUNTIME

    def test_nested_unknown_values(self):
        assert self._decide("sect['inner'] == 'a'", unknown_inputs={"sect|inner"}) is RUNTIME
        assert self._decide("sect.get('inner') == 'a'", unknown_inputs={"sect|inner"}) is RUNTIME
        assert self._decide("cond['a_value'] == 'x'", unknown_inputs={"cond|a_value"}) is RUNTIME
        assert self._decide("rep[1]['item'] == 'other'", unknown_inputs={"rep_1|item"}) is RUNTIME
        assert self._decide("rep[0]['item'] == 'keep'", unknown_inputs={"rep_1|item"}) is KEEP

    def test_unknown_conditional_selector_hides_the_case(self):
        # The case that is selected at runtime may not have the inputs the state holds.
        assert self._decide("cond['mode'] == 'a'", unknown_inputs={"cond|mode"}) is RUNTIME
        assert self._decide("cond['a_value'] == 'x'", unknown_inputs={"cond|mode"}) is RUNTIME

    @pytest.mark.parametrize(
        "filter_text",
        [
            "'b_value' in cond and cond['b_value'] == 'y'",
            "len(cond) > 2",
            "list(cond.values()) == []",
            "'a_value' not in cond",
            "bool(cond)",
            "'a_value' not in str(cond)",
            "'a_value' not in repr(cond)",
            "'a_value' not in f'{cond}'",
            "'a_value' not in '%s' % (cond,)",
        ],
    )
    def test_conditional_with_unknown_selector_cannot_be_inspected(self, filter_text):
        assert self._decide(filter_text, unknown_inputs={"cond|mode"}) is RUNTIME

    @pytest.mark.parametrize(
        "filter_text",
        [
            "list(rep[1].values())[0] is not None",
            "dict(rep[1].items())['item'] == 'other'",
            "rep[1].copy().get('item') == 'other'",
            "dict(rep[1])['item'] is not None",
            "{**rep[1]}['item'] is not None",
            "'keep' not in str(rep[1])",
            "'keep' not in repr(rep)",
            "'other' not in f'{rep[1]}'",
        ],
    )
    def test_unknown_value_is_not_exposed_through_values(self, filter_text):
        assert self._decide(filter_text, unknown_inputs={"rep_1|item"}) is RUNTIME

    @pytest.mark.parametrize("filter_text", ["str(flag) == 'False'", "repr(flag) == 'False'", "f'{flag}' == 'False'"])
    def test_unknown_value_has_no_text(self, filter_text):
        # Reading flag raises in the state; its value raises too where it is kept, e.g. as a repeat item.
        assert self._decide(filter_text, unknown_inputs={"flag"}) is RUNTIME

    def test_known_state_keeps_dict_views(self):
        # Wrapped state reads like a dict when nothing in it is unknown.
        assert (
            self._decide("sect.items() == {('inner', 'a')}", "list(sect.values()) == ['a']", unknown_inputs={"flag"})
            is KEEP
        )

    def test_keys_of_a_state_with_unknown_values_are_known(self):
        assert self._decide("'item' in rep[1] and len(rep[1]) == 1", unknown_inputs={"rep_1|item"}) is KEEP

    def test_any_dropping_filter_drops(self):
        assert self._decide("flag", "sel == 'yes'", unknown_inputs={"flag"}) is DROP
        assert self._decide("sel == 'yes'", "flag", unknown_inputs={"flag"}) is DROP

    def test_runtime_unless_a_filter_drops(self):
        assert self._decide("flag", "sel == 'no'", unknown_inputs={"flag"}) is RUNTIME

    def test_step_dataset_input_not_given_at_runtime_has_no_dataset(self):
        # The state holds a placeholder for an unconnected dataset input, but the step gets no dataset.
        state_inputs = {**STATE, "input": RUNTIME_VALUE}
        assert self._decide_for_step("input is not None", state_inputs, given_at_runtime=frozenset()) is DROP
        # Connected, or with a step default, the dataset is known only at runtime.
        assert self._decide_for_step("input is not None", state_inputs, given_at_runtime={"input"}) is RUNTIME

    def test_step_with_unknown_connections_counts_every_dataset_input_unknown(self):
        # The workflow editor builds a step from its form, without its connections.
        state_inputs = {**STATE, "input": RUNTIME_VALUE}
        assert self._decide_for_step("input is not None", state_inputs, given_at_runtime=None) is RUNTIME

    @pytest.mark.parametrize(
        "filter_text, step_defaults, decision",
        [
            ("sel == 'yes'", {"sel": "yes"}, KEEP),
            ("sect['inner'] == 'a'", {"sect|inner": "b"}, DROP),
            ("cond['a_value'] == 'x'", {"cond|a_value": "z"}, DROP),
        ],
    )
    def test_step_parameter_with_step_default_takes_it(self, filter_text, step_defaults, decision):
        # The step default replaces the parameter's value when the step runs, whatever the state holds,
        # also inside sections and conditionals.
        assert self._decide_for_step_with_defaults(filter_text, STATE, step_defaults) is decision

    def test_step_dataset_input_with_step_default_is_unknown(self):
        state_inputs = {**STATE, "input": RUNTIME_VALUE}
        step_defaults = {"input": {"class": "File", "location": "https://example.org/a.txt"}}
        assert self._decide_for_step_with_defaults("input is not None", state_inputs, step_defaults) is RUNTIME

    def test_step_parameter_set_at_runtime_with_step_default_is_unknown(self):
        # The value given when the workflow runs replaces the step default.
        state_inputs = {**STATE, "flag": RUNTIME_VALUE}
        assert self._decide_for_step_with_defaults("flag", state_inputs, {"flag": False}) is RUNTIME

    def test_connected_step_parameter_with_step_default_is_unknown(self):
        assert self._decide_for_step_with_defaults("flag", STATE, {"flag": False}, connected={"flag"}) is RUNTIME

    def _first_output_format(self, outputs: str) -> str | None:
        tool = self._init_tool(OUTPUTS_TOOL.replace("OUTPUTS", outputs), tool_id="fixed_formats")
        format: str | None = fixed_output_format(next(iter(tool.outputs.values())))
        return format

    @pytest.mark.parametrize(
        "outputs, format",
        [
            ('<data name="out" format="tabular" />', "tabular"),
            ('<data name="out" format="tabular"><filter>flag</filter></data>', "tabular"),
            (
                (
                    '<data name="out" format="tabular"><actions><action type="metadata" name="dbkey" default="hg19" />'
                    "</actions></data>"
                ),
                "tabular",
            ),
            ('<data name="out" format_source="input" />', None),
            ('<data name="out" format="input" />', None),
            ('<data name="out" format="data" />', None),
            ('<data name="out" format="auto" />', None),
            (
                (
                    '<data name="out" format="tabular"><change_format><when input="flag" value="true" format="txt" />'
                    "</change_format></data>"
                ),
                None,
            ),
            (
                (
                    '<data name="out" format="tabular"><actions><conditional name="flag"><when value="true">'
                    '<action type="format" default="txt" /></when></conditional></actions></data>'
                ),
                None,
            ),
            (
                (
                    '<data name="out" format="tabular"><discover_datasets pattern="__designation__" '
                    'assign_primary_output="true" /></data>'
                ),
                None,
            ),
            ('<collection name="out" type="list"><data name="a" format="tabular" /></collection>', None),
            ('<output name="out" type="integer" from="out" />', None),
            ('<data name="out" format="txt" from="out" />', None),
        ],
    )
    def test_fixed_output_format(self, outputs: str, format: str | None) -> None:
        assert self._first_output_format(outputs) == format

    @pytest.mark.parametrize(
        "filter_text, decision",
        [
            ("input.ext == 'txt'", KEEP),
            ("input.ext == 'tabular'", DROP),
            ("input.extension == 'txt'", KEEP),
            ("input.ext in ['tabular', 'csv']", DROP),
            ("input.ext.startswith('t')", KEEP),
        ],
    )
    def test_declared_extension_decides(self, filter_text: str, decision: OutputFilterDecision) -> None:
        assert self._decide(filter_text, unknown_inputs={"input"}, declared_extensions={"input": "txt"}) is decision

    @pytest.mark.parametrize(
        "filter_text",
        [
            "input.name == 'x'",
            "input.datatype is not None",
            "input.metadata.columns == 2",
            "input == 'txt'",
            "hasattr(input, 'dataset')",
            "input in {'txt'}",
        ],
    )
    def test_only_the_declared_extension_is_known(self, filter_text: str) -> None:
        assert self._decide(filter_text, unknown_inputs={"input"}, declared_extensions={"input": "txt"}) is RUNTIME

    @pytest.mark.parametrize(
        "filter_text, decision",
        [
            ("input is None", DROP),
            ("input is not None and input.ext == 'txt'", KEEP),
            ("input and input.ext == 'txt'", KEEP),
            ("not input", DROP),
        ],
    )
    def test_dataset_with_declared_extension_exists(self, filter_text: str, decision: OutputFilterDecision) -> None:
        assert self._decide(filter_text, unknown_inputs={"input"}, declared_extensions={"input": "txt"}) is decision

    def test_declared_extension_of_a_known_input_is_ignored(self) -> None:
        # Only unknown inputs are replaced; a known input keeps its value.
        assert self._decide("input is not None", declared_extensions={"input": "txt"}) is DROP

    def test_declared_extension_alongside_unknown_values(self) -> None:
        assert (
            self._decide(
                "input.ext == 'txt' and flag", unknown_inputs={"input", "flag"}, declared_extensions={"input": "txt"}
            )
            is RUNTIME
        )
        assert (
            self._decide(
                "input.ext == 'tabular' and flag",
                unknown_inputs={"input", "flag"},
                declared_extensions={"input": "txt"},
            )
            is DROP
        )


MULTI_OUTPUT_TOOL = """<tool id="filter_decisions_multi" name="filter_decisions_multi" version="1.0">
    <command>true</command>
    <inputs>
        <param name="flag" type="boolean" checked="false" />
        <param name="sel" type="select">
            <option value="yes">yes</option>
            <option value="no">no</option>
        </param>
    </inputs>
    <outputs>
        <data name="unfiltered" format="txt" />
        OUTPUTS
    </outputs>
</tool>
"""


class TestDecideOutputs(TestCase, tools_support.UsesTools):
    """Deciding every output of a tool at once, as a workflow step and a mapped-over run do."""

    def setUp(self):
        self.setup_app()

    def tearDown(self):
        self.tear_down_app()

    def _tool(self, filters: dict[str, str]):
        outputs = "\n".join(
            f'<data name="{name}" format="txt"><filter>{escape(text)}</filter></data>' for name, text in filters.items()
        )
        return self._init_tool(MULTI_OUTPUT_TOOL.replace("OUTPUTS", outputs), tool_id="filter_decisions_multi")

    def test_decides_each_output_as_decide_output_does(self):
        tool = self._tool({"runtime": "flag", "drop": "sel == 'yes'", "keep": "sel == 'no'"})
        state = {"flag": False, "sel": "no"}
        decisions = decide_outputs(tool, state, frozenset({"flag"}))
        assert decisions == {"unfiltered": KEEP, "runtime": RUNTIME, "drop": DROP, "keep": KEEP}
        assert decisions == {
            name: decide_output(tool, output, state, frozenset({"flag"})) for name, output in tool.outputs.items()
        }
        assert tool_has_output_filters(tool)

    def test_builds_the_state_with_unknown_values_once(self):
        tool = self._tool({f"out{index}": "flag or sel == 'no'" for index in range(5)})
        with mock.patch.object(
            execution_helpers, "_partially_known_state", wraps=execution_helpers._partially_known_state
        ) as build:
            decide_outputs(tool, {"flag": False, "sel": "no"}, frozenset({"flag"}))
        assert build.call_count == 1

    def test_builds_no_state_for_a_tool_without_filters(self):
        tool = self._init_tool(MULTI_OUTPUT_TOOL.replace("OUTPUTS", ""), tool_id="filter_decisions_multi")
        assert not tool_has_output_filters(tool)
        with mock.patch.object(execution_helpers, "_partially_known_state") as build:
            assert decide_outputs(tool, {"flag": False, "sel": "no"}, frozenset({"flag"})) == {"unfiltered": KEEP}
        build.assert_not_called()
