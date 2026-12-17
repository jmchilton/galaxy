"""Which outputs a tool state gives, and their name, format, visibility and collection structure.

Pins what ``DefaultToolAction.execute`` creates, and what the output planner describes without
creating anything. Uses the tools in ``test/functional/tools``."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import (
    Any,
    cast,
)

import pytest

from galaxy import model
from galaxy.app_unittest_utils import tools_support
from galaxy.managers.collections import DatasetCollectionManager
from galaxy.managers.context import ProvidesHistoryContext
from galaxy.objectstore import BaseObjectStore
from galaxy.objectstore.unittest_utils import Config as ObjectStoreConfig
from galaxy.schema.tool_outputs import (
    ToolOutputActions,
    ToolOutputPreview,
)
from galaxy.tool_util.unittest_utils import functional_test_tool_path
from galaxy.tools.actions import DefaultToolAction
from galaxy.tools.execute import (
    execute,
    MappingParameters,
)
from galaxy.tools.output_actions import post_job_actions_for_outputs
from galaxy.util.unittest import TestCase
from .test_actions import (
    MockObjectStore,
    MockTrans,
)

OUTPUT_FILTER_DEFAULTS = {
    "produce_out_1": False,
    "filter_text_1": "1",
    "produce_collection": False,
    "produce_paired_collection": False,
    "repeat": [],
}
STRUCTURED_LIKE_OPTIONAL_INPUT_TOOL = """<tool id="structured_like_optional" name="structured_like_optional" version="1.0">
    <command>true</command>
    <inputs>
        <param name="input1" type="data_collection" collection_type="list" optional="true" />
    </inputs>
    <outputs>
        <collection name="output" structured_like="input1" format="txt" />
    </outputs>
</tool>
"""
# The structure of the output follows an input that its filter checks for.
STRUCTURED_LIKE_FILTERED_TOOL = """<tool id="structured_like_filtered" name="structured_like_filtered" version="1.0">
    <command>true</command>
    <inputs>
        <param name="input1" type="data_collection" collection_type="list" optional="true" />
    </inputs>
    <outputs>
        <collection name="output" structured_like="input1" format="txt">
            <filter>input1</filter>
        </collection>
    </outputs>
</tool>
"""
# The label of the output reads an input of the case that its filter checks for.
LABEL_FILTERED_TOOL = """<tool id="label_filtered" name="label_filtered" version="1.0">
    <command>true</command>
    <inputs>
        <conditional name="cond">
            <param name="sel" type="select"><option value="a">a</option><option value="b">b</option></param>
            <when value="a"/>
            <when value="b"><param name="txt" type="text" value="x"/></when>
        </conditional>
    </inputs>
    <outputs>
        <data name="out" format="txt" label="${cond.txt}">
            <filter>cond['sel'] == 'b'</filter>
        </data>
    </outputs>
</tool>
"""
REPEAT_MATCHING_FILTER = [{"cond": {"select": "a", "inner_cond": {"inner_select": "2", "text": "x"}}}]


def _described(name: str, label: str | None, output_type: str, **fields: Any) -> ToolOutputPreview:
    return ToolOutputPreview(name=name, label=label, output_type=output_type, **fields)


class ToolOutputsTestCase(TestCase, tools_support.UsesTools):
    def setUp(self):
        self.setup_app()
        self.app.object_store = cast(BaseObjectStore, MockObjectStore())
        self.app.dataset_collection_manager = self.app[DatasetCollectionManager]
        self.history = model.History()
        self.trans = MockTrans(self.app, self.history)
        self.app.model.context.add(self.history)
        self.app.model.context.commit()

    def _execute(self, tool_file: str, incoming: dict[str, Any], **kwds: Any):
        tool = self._init_tool_for_path(functional_test_tool_path(tool_file))
        job, out_data, *_ = DefaultToolAction().execute(
            tool=tool,
            trans=cast(ProvidesHistoryContext, self.trans),
            history=self.history,
            incoming=incoming,
            **kwds,
        )
        return job, out_data

    def _planned(self, tool_file: str, incoming: dict[str, Any]) -> list[ToolOutputPreview]:
        tool = self._init_tool_for_path(functional_test_tool_path(tool_file))
        tool_action = cast(DefaultToolAction, tool.tool_action)
        planner = tool_action.preview_output_planner(
            cast(ProvidesHistoryContext, self.trans), tool, incoming, self.history
        )
        return planner.planned_outputs()

    def _collections(self, job: model.Job) -> dict[str, model.HistoryDatasetCollectionAssociation]:
        return {assoc.name: assoc.dataset_collection_instance for assoc in job.output_dataset_collection_instances}

    def _elements(self, hdca: model.HistoryDatasetCollectionAssociation) -> dict[str, tuple[str, bool]]:
        elements = {}
        for element in hdca.collection.elements:
            assert element.element_identifier and element.hda
            elements[element.element_identifier] = (element.hda.extension, element.hda.visible)
        return elements

    def _dataset(self, extension: str) -> model.HistoryDatasetAssociation:
        hda = model.HistoryDatasetAssociation(extension=extension)
        hda.dataset = model.Dataset()
        hda.dataset.state = "ok"
        self.history.add_dataset(hda)
        self.app.model.context.commit()
        return hda

    def _pair(self) -> model.HistoryDatasetCollectionAssociation:
        collection = model.DatasetCollection(collection_type="paired")
        for index, (identifier, extension) in enumerate([("forward", "txt"), ("reverse", "fasta")]):
            model.DatasetCollectionElement(
                collection=collection,
                element=self._dataset(extension),
                element_identifier=identifier,
                element_index=index,
            )
        hdca = model.HistoryDatasetCollectionAssociation(collection=collection, name="input pair")
        self.history.add_dataset_collection(hdca)
        self.app.model.context.commit()
        return hdca


class TestToolActionOutputs(ToolOutputsTestCase):

    @pytest.mark.parametrize(
        "state, expected_datasets, expected_collections",
        [
            pytest.param({}, [], [], id="all_filtered_by_default"),
            pytest.param({"produce_out_1": True}, ["out_1"], [], id="boolean_filter"),
            pytest.param({"filter_text_1": "bar"}, [], [], id="one_of_two_filters_passes"),
            pytest.param({"filter_text_1": "foo"}, ["out_2"], [], id="both_filters_pass"),
            pytest.param({"repeat": REPEAT_MATCHING_FILTER}, ["repeat_cond_output"], [], id="filter_on_repeat"),
            pytest.param({"produce_collection": True}, [], ["list_output"], id="collection_filter"),
        ],
    )
    def test_filters_decide_which_outputs_are_created(self, state, expected_datasets, expected_collections):
        job, out_data = self._execute("output_filter.xml", {**OUTPUT_FILTER_DEFAULTS, **state})

        assert sorted(out_data) == expected_datasets
        assert sorted(self._collections(job)) == expected_collections

    @pytest.mark.parametrize(
        "input_text, expected_changed_format",
        [
            pytest.param("foo", "fastqsolexa", id="first_when"),
            pytest.param("bar", "fastqillumina", id="second_when"),
            pytest.param("1", "txt", id="no_when_matches"),
        ],
    )
    def test_output_formats(self, input_text, expected_changed_format):
        incoming = {
            "input_data_1": self._dataset("fasta"),
            "input_data_2": self._dataset("tabular"),
            "input_text": input_text,
        }
        _, out_data = self._execute("output_format.xml", incoming)

        assert {name: data.extension for name, data in out_data.items()} == {
            "direct_output": "txt",
            # format="input" on a tool with profile < 16.04 takes the first data input's format
            "input_based_output": "fasta",
            "format_source_1_output": "fasta",
            "format_source_2_output": "tabular",
            "change_format_output": expected_changed_format,
        }

    def test_format_input_is_kept_literally_since_profile_16_04(self):
        _, out_data = self._execute("output_format_input.xml", {"input": self._dataset("tabular")})

        assert out_data["output"].extension == "input"

    def test_hidden_output_is_created_invisible_with_its_label(self):
        _, out_data = self._execute("discover_metadata_files.xml", {"input_bam": self._dataset("bam")})

        bam_output = out_data["bam_output"]
        assert (bam_output.name, bam_output.extension, bam_output.visible) == ("discovered bam", "txt", False)

    def test_static_collection_output(self):
        job, out_data = self._execute("collection_creates_pair.xml", {"input1": self._dataset("tabular")})

        hdca = self._collections(job)["paired_output"]
        assert (hdca.name, hdca.collection.collection_type, hdca.collection.populated_state) == (
            "Split Pair",
            "paired",
            "ok",
        )
        assert self._elements(hdca) == {"forward": ("txt", False), "reverse": ("tabular", False)}
        assert sorted(out_data) == ["paired_output|__part__|forward", "paired_output|__part__|reverse"]

    def test_discovered_collection_output_is_created_unpopulated(self):
        job, _ = self._execute("output_filter.xml", {**OUTPUT_FILTER_DEFAULTS, "produce_collection": True})

        hdca = self._collections(job)["list_output"]
        assert (hdca.name, hdca.collection.collection_type, hdca.collection.populated_state) == ("List", "list", "new")
        assert self._elements(hdca) == {}

    def test_structured_like_collection_copies_input_structure(self):
        job, _ = self._execute("collection_paired_structured_like.xml", {"input1": self._pair()})

        hdca = self._collections(job)["list_output"]
        assert (hdca.name, hdca.collection.collection_type) == ("Duplicate List", "paired")
        # inherit_format: each element takes the format of the matching input element
        assert self._elements(hdca) == {"forward": ("txt", False), "reverse": ("fasta", False)}

    def test_skipped_job_creates_its_outputs_as_skipped_nulls(self):
        state = {**OUTPUT_FILTER_DEFAULTS, "produce_out_1": True, "produce_collection": True}
        job, out_data = self._execute_writing_files("output_filter.xml", state, skip=True)

        assert job.state == job.states.SKIPPED
        assert sorted(out_data) == ["out_1"]
        out_1 = out_data["out_1"]
        assert (out_1.extension, out_1.state, out_1.blurb, out_1.visible) == ("expression.json", "ok", "skipped", False)
        hdca = self._collections(job)["list_output"]
        assert (hdca.visible, hdca.collection.populated_state) == (False, "ok")

    def test_asserted_output_kept_by_its_filter_is_created_as_usual(self):
        state = {**OUTPUT_FILTER_DEFAULTS, "produce_out_1": True}
        job, out_data = self._execute("output_filter.xml", state, asserted_outputs={"out_1"})

        assert job.state == job.states.NEW
        assert sorted(out_data) == ["out_1"]
        assert out_data["out_1"].state == "new"

    def test_asserted_output_dropped_by_its_filter_fails_the_job(self):
        job, out_data = self._execute("output_filter.xml", OUTPUT_FILTER_DEFAULTS, asserted_outputs={"out_1", "out_2"})

        message = (
            "The workflow step requires outputs 'out_1', 'out_2' to be present, but filter `produce_out_1 is True` "
            "drops 'out_1'; filter `filter_text_1 in [\"foo\", \"bar\"]` drops 'out_2'."
        )
        assert (job.state, job.info) == (job.states.ERROR, message)
        # The asserted outputs are created, in the error state, so jobs that read them don't run.
        assert sorted(out_data) == ["out_1", "out_2"]
        for data in out_data.values():
            assert (data.state, data.info, data.extension) == ("error", message, "txt")

    def test_asserted_discovered_collection_dropped_by_its_filter_fails_to_populate(self):
        job, _ = self._execute("output_filter.xml", OUTPUT_FILTER_DEFAULTS, asserted_outputs={"list_output"})

        assert job.state == job.states.ERROR
        collection = self._collections(job)["list_output"].collection
        assert (collection.populated_state, collection.populated_state_message) == ("failed", job.info)

    def _execute_tool(self, tool_xml: str, incoming: dict[str, Any], **kwds: Any):
        tool = self._init_tool(tool_xml)
        job, out_data, *_ = DefaultToolAction().execute(
            tool=tool, trans=cast(ProvidesHistoryContext, self.trans), history=self.history, incoming=incoming, **kwds
        )
        return job, out_data

    def test_asserted_collection_structured_like_the_input_its_filter_checks_for(self):
        job, _ = self._execute_tool(STRUCTURED_LIKE_FILTERED_TOOL, {"input1": None}, asserted_outputs={"output"})

        assert job.state == job.states.ERROR
        hdca = self._collections(job)["output"]
        # Created empty and failed; the type of an absent input stands in as a list.
        assert (hdca.name, hdca.collection.collection_type, hdca.collection.populated_state) == (
            "structured_like_filtered",
            "list",
            "failed",
        )
        assert hdca.collection.elements == []

    def test_asserted_output_labelled_from_the_case_its_filter_checks_for(self):
        incoming = {"cond": {"sel": "a", "__current_case__": 0}}
        job, out_data = self._execute_tool(LABEL_FILTERED_TOOL, incoming, asserted_outputs={"out"})

        assert job.state == job.states.ERROR
        out = out_data["out"]
        # The label is not rendered, it reads cond.txt, which case 'a' doesn't have.
        assert (out.name, out.extension, out.state) == ("label_filtered", "txt", "error")

    def test_skipped_job_with_asserted_outputs_fails(self):
        state = {**OUTPUT_FILTER_DEFAULTS, "produce_out_1": True}
        job, out_data = self._execute("output_filter.xml", state, skip=True, asserted_outputs={"out_1"})

        message = "The workflow step requires output 'out_1' to be present, but its 'when' condition skipped this job."
        assert (job.state, job.info) == (job.states.ERROR, message)
        assert (out_data["out_1"].state, out_data["out_1"].extension) == ("error", "txt")

    def test_skipped_job_asserting_another_tools_outputs_is_skipped(self):
        state = {**OUTPUT_FILTER_DEFAULTS, "produce_out_1": True}
        job, _ = self._execute_writing_files("output_filter.xml", state, skip=True, asserted_outputs={"not_an_output"})

        assert job.state == job.states.SKIPPED

    def test_type_source_collection_takes_input_collection_type(self):
        incoming = {"header": self._dataset("tabular"), "input_collect": self._pair()}
        job, _ = self._execute("collection_type_source.xml", incoming)

        hdca = self._collections(job)["list_output"]
        assert (hdca.name, hdca.collection.collection_type, hdca.collection.populated_state) == (
            "Duplicate List",
            "paired",
            "new",
        )

    def _execute_tool(self, tool_xml: str, incoming: dict[str, Any], **kwds: Any):
        tool = self._init_tool(tool_xml)
        job, out_data, *_ = DefaultToolAction().execute(
            tool=tool, trans=cast(ProvidesHistoryContext, self.trans), history=self.history, incoming=incoming, **kwds
        )
        return job, out_data

    def _implicit_collection_element(self, collection_type: str) -> model.DatasetCollectionElement:
        """An element of the implicit collection of a mapped-over run, for its job to fill."""
        collection = model.DatasetCollection(collection_type=collection_type)
        return model.DatasetCollectionElement(
            collection=collection,
            element=model.DatasetCollectionElement.UNINITIALIZED_ELEMENT,
            element_identifier="a",
            element_index=0,
        )

    @contextmanager
    def _disk_object_store(self) -> Iterator[None]:
        """Store datasets on disk, for jobs that write files when they are created, e.g. the nulls of placeholders."""
        previous = model.Dataset.object_store
        with ObjectStoreConfig(store_by="uuid") as (_, object_store):
            self.app.object_store = object_store
            model.Dataset.object_store = object_store
            try:
                yield
            finally:
                model.Dataset.object_store = previous

    def _execute_writing_files(self, tool_file: str, incoming: dict[str, Any], **kwds: Any):
        """Execute like ``_execute``, on a disk object store, for jobs that write the datasets they create complete."""
        with self._disk_object_store():
            return self._execute(tool_file, incoming, **kwds)

    def test_mapped_job_fills_dropped_output_without_its_label(self):
        element = self._implicit_collection_element("list")
        incoming = {"cond": {"sel": "a", "__current_case__": 0}}

        with self._disk_object_store():
            self._execute_tool(LABEL_FILTERED_TOOL, incoming, dataset_collection_elements={"out": element})

            # The label reads cond.txt, which case 'a' doesn't have: the null takes the default name.
            hda = element.hda
            assert hda is not None
            assert (hda.name, hda.extension, hda.visible, hda.blurb) == (
                "label_filtered",
                "expression.json",
                False,
                "skipped",
            )
            with open(hda.get_file_name()) as null:
                assert null.read() == "null"

    def test_mapped_job_fills_dropped_collection_structured_like_the_input_its_filter_checks_for(self):
        element = self._implicit_collection_element("list:list")

        self._execute_tool(
            STRUCTURED_LIKE_FILTERED_TOOL, {"input1": None}, dataset_collection_elements={"output": element}
        )

        # The structure of an absent input can't be followed: an empty collection, as for discovered elements.
        child = element.child_collection
        assert child is not None
        assert (child.collection_type, child.elements, child.populated_state) == ("list", [], "ok")


class TestPreviewOutputPlanner(ToolOutputsTestCase):
    def test_structured_like_an_empty_optional_input(self):
        tool = self._init_tool(STRUCTURED_LIKE_OPTIONAL_INPUT_TOOL)
        tool_action = cast(DefaultToolAction, tool.tool_action)
        planner = tool_action.preview_output_planner(
            cast(ProvidesHistoryContext, self.trans), tool, {"input1": None}, self.history
        )

        assert planner.planned_outputs() == [_described("output", "structured_like_optional", "collection")]

    def test_format_input_since_profile_16_04_is_left_to_the_job(self):
        planned = self._planned("output_format_input.xml", {"input": self._dataset("tabular")})

        assert planned == [_described("output", "output_format_input on dataset 1", "data", format=None)]

    def test_format_changed_by_actions_is_left_to_the_job(self):
        incoming = {
            "input_cond": {"__current_case__": 1, "dispatch": "do", "input": self._dataset("tabular")},
            "asection": {"abool": True},
        }

        planned = self._planned("output_action_change_format.xml", incoming)

        assert planned == [_described("out1", "output_action_change_format on dataset 1", "data", format=None)]

    def test_hidden_output_that_discovers_datasets(self):
        planned = self._planned("discover_metadata_files.xml", {"input_bam": self._dataset("bam")})

        assert planned == [_described("bam_output", "discovered bam", "data", format="txt", hidden=True, dynamic=True)]

    def test_static_collection_with_mixed_formats(self):
        planned = self._planned("collection_creates_pair.xml", {"input1": self._dataset("tabular")})

        assert planned == [
            _described("paired_output", "Split Pair", "collection", collection_type="paired", element_count=2)
        ]

    def test_structured_like_collection(self):
        planned = self._planned("collection_paired_structured_like.xml", {"input1": self._pair()})

        # inherit_format gives the elements txt and fasta, so the collection has no single format
        assert planned == [
            _described("list_output", "Duplicate List", "collection", collection_type="paired", element_count=2)
        ]

    def test_type_source_collection_discovers_its_elements(self):
        incoming = {"header": self._dataset("tabular"), "input_collect": self._pair()}

        planned = self._planned("collection_type_source.xml", incoming)

        assert planned == [
            _described("list_output", "Duplicate List", "collection", collection_type="paired", dynamic=True)
        ]

    def test_expression_output(self):
        planned = self._planned("expression_forty_two.xml", {})

        assert planned == [_described("out1", "expression_forty_two", "parameter")]


class _SingleToolToolbox:
    def __init__(self, tool):
        self.tool = tool

    def get_tool(self, tool_id, exact=False):
        return self.tool


class TestRerunRemap(ToolOutputsTestCase):
    def setUp(self):
        super().setUp()
        user = model.User(email="remap@example.org", password="password")
        self.app.model.context.add(user)
        self.app.model.context.commit()
        self.trans.user = user
        # The only tool of the toolbox, which the remap asks whether old and new job ran the same tool
        self.toolbox_tool = self._init_tool_for_path(functional_test_tool_path("environment_variables.xml"))
        self.app._toolbox = cast(Any, _SingleToolToolbox(self.toolbox_tool))
        # execute only remaps a rerun's dependent jobs when jobs are tracked in the database
        self.app.config.track_jobs_in_database = True

    @pytest.mark.parametrize(
        "of_workflow, typed_parameters, expected_actions",
        [
            # Runtime actions of a workflow run have no workflow step; the rerun keeps them all.
            (True, True, ["DeleteDatasetAction", "HideDatasetAction"]),
            # Output changes asked for a tool run come with the rerun request; other actions, e.g. of
            # an earlier rerun of a workflow job, stay.
            (False, True, ["DeleteDatasetAction"]),
            # The rerun form of a tool without typed parameters can't restore them, so they stay.
            (False, False, ["DeleteDatasetAction", "HideDatasetAction"]),
        ],
    )
    def test_rerun_takes_over_post_job_actions_of_the_old_job(self, of_workflow, typed_parameters, expected_actions):
        if not typed_parameters:
            # As for a tool whose parameter model can't be built
            self.toolbox_tool.parameters = None
        old_job, _ = self._execute("environment_variables.xml", {"inttest": "1"})
        old_job.add_post_job_action(model.PostJobAction("DeleteDatasetAction", output_name="out_file1"))
        old_job.add_post_job_action(model.PostJobAction("HideDatasetAction", output_name="out_file1"))
        if of_workflow:
            self._run_by_workflow_step(old_job)
        self.app.model.context.commit()
        new_job, out_data = self._execute("environment_variables.xml", {"inttest": "2"})

        self._remap(old_job, new_job, out_data)

        self.app.model.context.commit()
        self.app.model.context.refresh(new_job)
        assert sorted(pjaa.post_job_action.action_type for pjaa in new_job.post_job_actions) == expected_actions

    def test_rerun_of_a_rerun_workflow_job_keeps_the_workflow_step_actions(self):
        old_job, _ = self._execute("environment_variables.xml", {"inttest": "1"})
        workflow_step = self._run_by_workflow_step(self._execute("environment_variables.xml", {"inttest": "0"})[0])
        old_job.add_post_job_action(model.PostJobAction("HideDatasetAction", workflow_step, output_name="out_file1"))
        self.app.model.context.commit()
        new_job, out_data = self._execute("environment_variables.xml", {"inttest": "2"})

        self._remap(old_job, new_job, out_data)

        self.app.model.context.commit()
        self.app.model.context.refresh(new_job)
        assert [pjaa.post_job_action.action_type for pjaa in new_job.post_job_actions] == ["HideDatasetAction"]

    def test_rename_asked_for_the_rerun_wins_over_the_workflow_step(self):
        old_job, _ = self._execute("environment_variables.xml", {"inttest": "1"})
        workflow_step = self._run_by_workflow_step(old_job)
        model.PostJobAction(
            "RenameDatasetAction", workflow_step, output_name="out_file1", action_arguments={"newname": "step name"}
        )
        self.app.model.context.commit()
        params = {"inttest": "2"}

        # As a tool run executes the jobs of its request
        tracker = execute(
            cast(ProvidesHistoryContext, self.trans),
            self.toolbox_tool,
            MappingParameters(params, [params]),
            self.history,
            rerun_remap_job_id=old_job.id,
            post_job_actions=post_job_actions_for_outputs(
                self.toolbox_tool, {"out_file1": ToolOutputActions(rename="my name")}
            ),
        )

        assert [(name, hda.name) for name, hda in tracker.output_datasets] == [("out_file1", "my name")]

    def _use_output_filter_tool(self) -> None:
        self.toolbox_tool = self._init_tool_for_path(functional_test_tool_path("output_filter.xml"))
        self.app._toolbox = cast(Any, _SingleToolToolbox(self.toolbox_tool))

    def _paused_job_reading(self, hda: model.HistoryDatasetAssociation) -> model.Job:
        job = model.Job()
        job.user = self.trans.user
        job.add_input_dataset("input1", hda)
        job.state = job.states.PAUSED
        self.app.model.context.add(job)
        return job

    def test_rerun_without_an_output_remaps_the_dependents_of_the_others(self):
        self._use_output_filter_tool()
        both = {**OUTPUT_FILTER_DEFAULTS, "produce_out_1": True, "filter_text_1": "foo"}
        old_job, old_out_data = self._execute("output_filter.xml", both)
        reads_out_1 = self._paused_job_reading(old_out_data["out_1"])
        reads_out_2 = self._paused_job_reading(old_out_data["out_2"])
        self.app.model.context.commit()
        new_job, out_data = self._execute("output_filter.xml", {**both, "produce_out_1": False})
        assert sorted(out_data) == ["out_2"]

        self._remap(old_job, new_job, out_data)

        assert reads_out_2.state == reads_out_2.states.NEW
        assert reads_out_2.input_datasets[0].dataset == out_data["out_2"]
        # The rerun has no out_1 for it: it stays paused on the old output.
        assert reads_out_1.state == reads_out_1.states.PAUSED
        assert reads_out_1.input_datasets[0].dataset == old_out_data["out_1"]

    def test_rerun_of_a_workflow_job_keeps_the_assertions_of_its_step(self):
        self._use_output_filter_tool()
        state = {**OUTPUT_FILTER_DEFAULTS, "produce_out_1": True}
        old_job, _ = self._execute("output_filter.xml", state)
        workflow_step = self._run_by_workflow_step(old_job)
        model.PostJobAction("AssertOutputPresentAction", workflow_step, output_name="out_1")
        self.app.model.context.commit()

        new_job, out_data = self._execute(
            "output_filter.xml", {**state, "produce_out_1": False}, rerun_remap_job_id=old_job.id
        )

        assert new_job.state == new_job.states.ERROR
        assert out_data["out_1"].state == "error"

    def _run_by_workflow_step(self, job: model.Job) -> model.WorkflowStep:
        workflow = model.Workflow()
        workflow_step = model.WorkflowStep()
        workflow_step.order_index = 0
        workflow.steps = [workflow_step]
        invocation = model.WorkflowInvocation()
        invocation.workflow = workflow
        invocation.history = self.history
        invocation_step = model.WorkflowInvocationStep()
        invocation_step.workflow_invocation = invocation
        invocation_step.workflow_step = workflow_step
        invocation_step.job = job
        self.app.model.context.add(invocation_step)
        return workflow_step

    def _remap(self, old_job: model.Job, new_job: model.Job, out_data) -> None:
        DefaultToolAction()._remap_job_on_rerun(
            cast(ProvidesHistoryContext, self.trans),
            self.toolbox_tool,
            None,
            old_job.id,
            new_job,
            out_data,
        )
