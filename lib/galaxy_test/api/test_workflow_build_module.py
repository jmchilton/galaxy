from typing import Any

from galaxy_test.base.populators import (
    skip_without_tool,
    WorkflowPopulator,
)
from ._framework import ApiTestCase


class TestBuildWorkflowModule(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.workflow_populator = WorkflowPopulator(self.galaxy_interactor)

    @skip_without_tool("select_from_url")
    def test_build_module_filter_dynamic_select(self):
        # Verify that filtering on parameters that depend on parameter and validators works
        # fine in workflow building mode.
        module = self.workflow_populator.build_module(step_type="tool", content_id="select_from_url")
        assert not module["errors"], module["errors"]

    @skip_without_tool("format_source_in_conditional")
    def test_build_module_with_unresolvable_conditional_case(self):
        # A conditional value the tool no longer offers (e.g. after switching to an
        # older tool version) leaves the conditional on its default case, whose data
        # parameters must still be serializable as runtime values.
        module = self.workflow_populator.build_module(
            step_type="tool",
            content_id="format_source_in_conditional",
            inputs={"cond|select": "removed_option"},
        )
        assert module["errors"]["cond|select"]
        assert module["tool_state"]["cond"]["select"] == "removed_option"
        assert module["tool_state"]["cond"]["input1"] == {"__class__": "RuntimeValue"}

    @skip_without_tool("column_param_list")
    def test_build_module_multiple_data_column_input(self):
        module = self.workflow_populator.build_module(
            step_type="tool",
            content_id="column_param_list",
            inputs={"col": {"__class__": "ConnectedValue"}},
        )
        inputs = {step_input["name"]: step_input for step_input in module["inputs"]}
        assert inputs["col"]["type"] == "data_column"
        assert inputs["col"]["multiple"] is True

    @skip_without_tool("column_param")
    def test_build_module_single_data_column_input(self):
        module = self.workflow_populator.build_module(
            step_type="tool",
            content_id="column_param",
            inputs={"col": {"__class__": "ConnectedValue"}},
        )
        inputs = {step_input["name"]: step_input for step_input in module["inputs"]}
        assert inputs["col"]["type"] == "data_column"
        assert inputs["col"]["multiple"] is False

    @skip_without_tool("multi_select")
    def test_build_module_multiple_select_input(self):
        module = self.workflow_populator.build_module(
            step_type="tool",
            content_id="multi_select",
            inputs={"select_ex": {"__class__": "ConnectedValue"}},
        )
        inputs = {step_input["name"]: step_input for step_input in module["inputs"]}
        assert inputs["select_ex"]["type"] == "select"
        assert inputs["select_ex"]["multiple"] is True

    @skip_without_tool("output_filter_with_input")
    def test_build_module_offers_output_filtered_on_parameter_given_at_runtime(self):
        # out_1's filter, produce_out_1 is True, reads a value given when the step runs, so the
        # step may have out_1. out_2's filters read filter_text_1, which is set and drops it.
        for value_class in ("ConnectedValue", "RuntimeValue"):
            module = self.workflow_populator.build_module(
                step_type="tool",
                content_id="output_filter_with_input",
                inputs={"produce_out_1": {"__class__": value_class}},
            )
            assert [output["name"] for output in module["outputs"]] == ["out_1", "out_3"], value_class

    @skip_without_tool("output_filter_with_input_optional")
    def test_build_module_decides_output_filtered_on_optional_dataset_from_connections(self):
        # out_2's filter reads input_2, an optional dataset input. With the step's connections
        # given, an unconnected input_2 has no dataset and drops out_2, as on reload and at runtime,
        # unless a step default gives it one.
        connection = [{"id": 0, "output_name": "output"}]
        default = {"input_2": {"default": {"class": "File", "location": "https://example.org/input.txt"}}}
        cases = [
            ({"input_1": connection}, None, ["out_1"]),
            ({"input_1": connection, "input_2": []}, None, ["out_1"]),
            ({"input_1": connection, "input_2": connection}, None, ["out_1", "out_2"]),
            ({"input_1": connection}, default, ["out_1", "out_2"]),
            # connections not known: input_2 may be connected
            (None, None, ["out_1", "out_2"]),
        ]
        for input_connections, step_in, expected in cases:
            extra: dict[str, Any] = {}
            if input_connections is not None:
                extra["input_connections"] = input_connections
            if step_in is not None:
                extra["in"] = step_in
            module = self._build_tool_module("output_filter_with_input_optional", **extra)
            assert _output_names(module) == expected, (input_connections, step_in)

    @skip_without_tool("output_filter_on_text_value")
    def test_build_module_reads_parameter_step_default_as_jobs_get_it(self):
        # The step default replaces text when the step runs, and the jobs get it as written, the
        # number 7, not the text "7" the form shows. A default whose form value the user changed is
        # dropped, as on save.
        connections = {"input_1": [{"id": 0, "output_name": "output"}]}
        cases = [
            ("7", ["always", "is_number_7"]),
            ("8", ["always"]),
        ]
        for form_value, expected in cases:
            module = self._build_tool_module(
                "output_filter_on_text_value",
                inputs={"text": form_value},
                input_connections=connections,
                **{"in": {"text": {"default": 7}}},
            )
            assert _output_names(module) == expected, form_value

    @skip_without_tool("output_filter_with_input")
    def test_build_module_refreshes_outputs_from_step_tool_state(self):
        # The editor refreshes a step's outputs from its tool state, without form values, when
        # its connections change. The state is kept, not reset to the tool's defaults.
        module = self._build_tool_module(
            "output_filter_with_input", inputs={"produce_out_1": "true", "filter_text_1": "foo"}
        )
        assert _output_names(module) == ["out_1", "out_2", "out_3"]
        refreshed = self._refresh_outputs(
            "output_filter_with_input", module["tool_state"], {"input_1": [{"id": 0, "output_name": "output"}]}
        )
        assert list(refreshed) == ["outputs"]
        assert _output_names(refreshed) == ["out_1", "out_2", "out_3"]

    @skip_without_tool("output_filter_with_input")
    def test_build_module_refreshes_outputs_from_partial_step_tool_state(self):
        # A state missing parameters is filled with their defaults.
        refreshed = self._refresh_outputs("output_filter_with_input", {"produce_out_1": "true"}, {})
        assert _output_names(refreshed) == ["out_1", "out_3"]

    @skip_without_tool("output_filter_with_input_optional")
    @skip_without_tool("output_filter_with_input")
    def test_build_module_refreshes_outputs_of_loaded_editor_step(self):
        workflow_id = self.workflow_populator.upload_yaml_workflow("""
class: GalaxyWorkflow
inputs:
  input1: data
steps:
  filtered:
    tool_id: output_filter_with_input
    in:
      input_1: input1
    tool_state:
      produce_out_1: true
      filter_text_1: foo
  optional:
    tool_id: output_filter_with_input_optional
    in:
      input_1: input1
      input_2: input1
""")
        editor_workflow = self.workflow_populator.download_workflow(workflow_id, style="editor")
        steps = {step["label"]: step for step in editor_workflow["steps"].values() if step["type"] == "tool"}
        filtered, optional = steps["filtered"], steps["optional"]
        # The editor's tool state, as loaded, encodes each value as JSON.
        assert isinstance(filtered["tool_state"]["produce_out_1"], str)
        refreshed = self._refresh_outputs(
            "output_filter_with_input", filtered["tool_state"], filtered["input_connections"]
        )
        assert _output_names(refreshed) == ["out_1", "out_2", "out_3"]
        assert _output_names(optional) == ["out_1", "out_2"]
        connections = {"input_1": optional["input_connections"]["input_1"]}
        refreshed = self._refresh_outputs("output_filter_with_input_optional", optional["tool_state"], connections)
        assert _output_names(refreshed) == ["out_1"]
        assert filtered["outputs_depend_on_connections"] is True

    @skip_without_tool("output_filter_with_input_optional")
    def test_build_module_refresh_keeps_asserted_outputs(self):
        # Refreshing hides out_2 when input_2 is disconnected, unless the step asserts it present: an
        # asserted output stays offered, so its connections and its assertion stay editable.
        connections = {"input_1": [{"id": 0, "output_name": "output"}]}
        refreshed = self._refresh_outputs("output_filter_with_input_optional", {}, connections)
        assert _output_names(refreshed) == ["out_1"]
        post_job_actions = {
            "AssertOutputPresentActionout_2": {
                "action_type": "AssertOutputPresentAction",
                "output_name": "out_2",
                "action_arguments": {},
            }
        }
        refreshed = self._refresh_outputs(
            "output_filter_with_input_optional", {}, connections, post_job_actions=post_job_actions
        )
        assert _output_names(refreshed) == ["out_1", "out_2"]

    @skip_without_tool("output_filter_with_input")
    @skip_without_tool("cat1")
    def test_build_module_says_whether_outputs_depend_on_connections(self):
        # Only a tool with output filters needs its outputs refreshed when its connections change.
        assert self._build_tool_module("output_filter_with_input")["outputs_depend_on_connections"] is True
        assert self._build_tool_module("cat1")["outputs_depend_on_connections"] is False

    def _build_tool_module(self, tool_id: str, inputs=None, **extra):
        return self.workflow_populator.build_module(step_type="tool", content_id=tool_id, inputs=inputs, **extra)

    def _refresh_outputs(self, tool_id: str, tool_state, input_connections, **extra):
        """Refresh a tool step's outputs from its tool state and connections, as the editor does."""
        return self.workflow_populator.build_module(
            step_type="tool",
            tool_id=tool_id,
            refresh_outputs=True,
            tool_state=tool_state,
            input_connections=input_connections,
            **extra,
        )

    def test_build_module_multiple_integer_parameter(self):
        module = self.workflow_populator.build_module(
            step_type="parameter_input",
            inputs={
                "parameter_definition|parameter_type": "integer",
                "parameter_definition|multiple": True,
            },
        )
        assert not module["errors"], module["errors"]
        assert module["outputs"][0]["type"] == "integer"
        assert module["outputs"][0]["multiple"] is True

    def test_build_module_multiple_integer_parameter_list_default(self):
        module = self._build_multiple_integer_parameter_module([1, 2])
        assert not module["errors"], module["errors"]
        specify_default = module["tool_state"]["parameter_definition"]["optional"]["specify_default"]
        assert specify_default["default"] == [1, 2]
        (parameter_definition,) = module["config_form"]["inputs"]
        (integer_case,) = (case for case in parameter_definition["cases"] if case["value"] == "integer")
        default_field = _find_input(integer_case["inputs"], "default")
        assert default_field["multiple"] is True

    def test_build_module_multiple_integer_parameter_rejects_comma_separated_default(self):
        module = self._build_multiple_integer_parameter_module("1,2")
        assert "an integer is required" in str(module["errors"]), module["errors"]

    def _build_multiple_integer_parameter_module(self, default):
        return self.workflow_populator.build_module(
            step_type="parameter_input",
            inputs={
                "parameter_definition|parameter_type": "integer",
                "parameter_definition|multiple": True,
                "parameter_definition|optional|optional": "false",
                "parameter_definition|optional|specify_default|specify_default": True,
                "parameter_definition|optional|specify_default|default": default,
            },
        )

    def test_build_module_flags_inverted_numeric_bounds(self):
        inputs = {
            "parameter_definition|parameter_type": "integer",
            "parameter_definition|optional|optional": "false",
            "parameter_definition|min": "5",
            "parameter_definition|max": "1",
        }
        module = self.workflow_populator.build_module(step_type="parameter_input", inputs=inputs)
        assert module["errors"] == "A workflow input has a minimum (5) greater than its maximum (1)."
        inputs["parameter_definition|max"] = "10"
        module = self.workflow_populator.build_module(step_type="parameter_input", inputs=inputs)
        assert module["errors"] is None


def _find_input(inputs, name):
    for input in inputs:
        if input.get("name") == name:
            return input
        for case in input.get("cases", []):
            if (found := _find_input(case["inputs"], name)) is not None:
                return found
    return None


def _output_names(module):
    return [output["name"] for output in module["outputs"]]
