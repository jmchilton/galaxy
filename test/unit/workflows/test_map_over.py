from typing import (
    Any,
    cast,
)

import pytest

from galaxy import model
from galaxy.managers.collections import DatasetCollectionManager
from galaxy.managers.context import ProvidesHistoryContext
from galaxy.model.dataset_collections.matching import (
    CollectionsToMatch,
    MatchingCollections,
)
from galaxy.workflow.map_over import MapOverPlanner
from galaxy.workflow.modules import (
    InputDescription,
    WorkflowModuleInjector,
)
from galaxy.workflow.run import WorkflowProgress
from .workflow_support import MockTrans

WhenValues = list[bool | None]

DATASET_INPUT = InputDescription(name="input", label="input", input_type="dataset", multiple=False)
MULTIPLE_DATASETS_INPUT = InputDescription(name="input", label="input", input_type="dataset", multiple=True)


@pytest.fixture
def trans() -> ProvidesHistoryContext:
    mock_trans = MockTrans()
    mock_trans.app.dataset_collection_manager = mock_trans.app[DatasetCollectionManager]
    return cast(ProvidesHistoryContext, mock_trans)


def _collection(collection_type: str, elements: dict[str, Any]) -> model.DatasetCollection:
    """Build a transient collection, with a dict for each nested collection and None for each dataset."""
    collection = model.DatasetCollection(collection_type=collection_type)
    collection.populated_state = model.DatasetCollection.populated_states.OK
    for index, (identifier, children) in enumerate(elements.items()):
        if children is None:
            element: Any = model.HistoryDatasetAssociation(name=identifier)
        else:
            element = _collection(collection_type.split(":", 1)[1], children)
        model.DatasetCollectionElement(
            collection=collection, element=element, element_identifier=identifier, element_index=index
        )
    return collection


def _hdca(collection_type: str, elements: dict[str, Any]) -> model.HistoryDatasetCollectionAssociation:
    return model.HistoryDatasetCollectionAssociation(collection=_collection(collection_type, elements))


def _elements(size: int) -> dict[str, Any]:
    return {f"element{index}": None for index in range(size)}


def _list(size: int) -> model.HistoryDatasetCollectionAssociation:
    return _hdca("list", _elements(size))


def _nested_list(*sizes: int) -> model.HistoryDatasetCollectionAssociation:
    """A list of lists with these numbers of elements."""
    return _hdca("list:list", {f"outer{index}": _elements(size) for index, size in enumerate(sizes)})


def _map_subworkflow_over(
    trans: ProvidesHistoryContext, hdca: model.HistoryDatasetCollectionAssociation, when_values: WhenValues
) -> MatchingCollections:
    collections_to_match = CollectionsToMatch()
    collections_to_match.add("input", hdca)
    collection_info = trans.app.dataset_collection_manager.match_collections(collections_to_match)
    assert collection_info
    collection_info.when_values = when_values
    return collection_info


def _when_values_of_step(
    trans: ProvidesHistoryContext,
    subworkflow_collection_info: MatchingCollections,
    data: model.HistoryDatasetCollectionAssociation,
    input_description: InputDescription = DATASET_INPUT,
) -> WhenValues:
    """The ``when`` value of each execution of a step in the mapped subworkflow, with ``data`` as its input."""
    upstream_step = model.WorkflowStep()
    upstream_step.id = 1
    step = model.WorkflowStep()
    connection = model.WorkflowStepConnection()
    connection.output_step = upstream_step
    connection.output_name = "output"
    connection.input_step_input = step.get_or_add_input(input_description["name"])

    progress = WorkflowProgress(
        model.WorkflowInvocation(),
        inputs_by_step_id={},
        module_injector=WorkflowModuleInjector(trans),
        param_map={},
        subworkflow_collection_info=subworkflow_collection_info,
    )
    progress.outputs[upstream_step.id] = {"output": data}
    collection_info = MapOverPlanner(trans).plan_map_over(progress, step, [input_description])
    assert collection_info
    return [when_value for _elements, when_value in collection_info.slice_collections()]


def test_empty_subworkflow_map_over_has_no_when_values(trans: ProvidesHistoryContext):
    subworkflow = _map_subworkflow_over(trans, _list(0), [])
    assert _when_values_of_step(trans, subworkflow, _list(2)) == [None, None]


@pytest.mark.parametrize("when_value", [True, False])
def test_single_when_value_applies_to_every_element_of_other_list(trans: ProvidesHistoryContext, when_value: bool):
    subworkflow = _map_subworkflow_over(trans, _list(1), [when_value])
    assert _when_values_of_step(trans, subworkflow, _list(3)) == [when_value] * 3


def test_when_value_covers_every_deeper_element(trans: ProvidesHistoryContext):
    subworkflow = _map_subworkflow_over(trans, _list(3), [True, True, False])
    # The second element is an empty list, so its value is not used.
    assert _when_values_of_step(trans, subworkflow, _nested_list(2, 0, 3)) == [True, True, False, False, False]


def test_when_value_of_nested_dataset_covers_every_deeper_element(trans: ProvidesHistoryContext):
    subworkflow = _map_subworkflow_over(trans, _nested_list(2, 1), [True, False, True])
    split = _hdca(
        "list:list:list",
        {"outer0": {"element0": _elements(2), "element1": _elements(1)}, "outer1": {"element0": _elements(2)}},
    )
    assert _when_values_of_step(trans, subworkflow, split) == [True, True, False, True, True]


# The next three tests record what Galaxy does today, not what it should do. The step's executions have no
# counterpart among the subworkflow's, so their values are looked up by position in the outermost list.


def test_when_values_of_unrelated_shorter_list_follow_position(trans: ProvidesHistoryContext):
    subworkflow = _map_subworkflow_over(trans, _list(3), [True, False, True])
    assert _when_values_of_step(trans, subworkflow, _list(2)) == [True, False]


def test_when_values_of_unrelated_nested_list_follow_outermost_position(trans: ProvidesHistoryContext):
    subworkflow = _map_subworkflow_over(trans, _nested_list(1, 2), [True, False, True])
    assert _when_values_of_step(trans, subworkflow, _nested_list(2, 1)) == [True, True, False]


def test_when_values_of_step_taking_whole_inner_lists_follow_outermost_position(trans: ProvidesHistoryContext):
    data = _nested_list(2, 2)
    subworkflow = _map_subworkflow_over(trans, data, [True, False, False, True])
    assert _when_values_of_step(trans, subworkflow, data, MULTIPLE_DATASETS_INPUT) == [True, False]
