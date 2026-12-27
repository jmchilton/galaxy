import pytest

from galaxy import model
from galaxy.model.dataset_collections.matching import (
    CollectionsToMatch,
    MatchingCollections,
)
from galaxy.model.dataset_collections.type_description import CollectionTypeDescriptionFactory
from galaxy.tools.parameters.meta import order_multi_input_loops
from galaxy.util.permutations import build_combos


def _list(*identifiers: str) -> model.HistoryDatasetCollectionAssociation:
    collection = model.DatasetCollection(collection_type="list", populated=True)
    for index, identifier in enumerate(identifiers):
        model.DatasetCollectionElement(
            collection=collection,
            element=model.HistoryDatasetAssociation(),
            element_identifier=identifier,
            element_index=index,
        )
    return model.HistoryDatasetCollectionAssociation(collection=collection)


def _leaf_identifiers(structure, outer=()):
    for identifier, child in structure.children:
        if child.is_leaf:
            yield (*outer, identifier)
        else:
            yield from _leaf_identifiers(child, (*outer, identifier))


def _executions_by_output_element(linked, unlinked):
    """The inputs of each execution, by the identifiers of the output element it fills."""
    collections_to_match = CollectionsToMatch()
    for inputs, is_linked in ((linked, True), (unlinked, False)):
        for name, identifiers in inputs.items():
            collections_to_match.add(name, _list(*identifiers), linked=is_linked)
    matched = MatchingCollections.for_collections(collections_to_match, CollectionTypeDescriptionFactory())
    assert matched
    executions = build_combos({}, order_multi_input_loops(linked, unlinked, collections_to_match), nested=False)
    return dict(zip(_leaf_identifiers(matched.structure), executions, strict=True))


def test_linked_and_unlinked_collections_line_up_with_outputs():
    linked = {"a": ["a1", "a2", "a3"], "b": ["b1", "b2", "b3"]}
    executions = _executions_by_output_element(linked, {"x": ["x1", "x2"]})
    assert len(executions) == 6
    for (x_identifier, a_identifier), inputs in executions.items():
        assert inputs == {"x": x_identifier, "a": a_identifier, "b": a_identifier.replace("a", "b")}


def test_unlinked_collections_line_up_with_outputs_in_any_input_order():
    executions = _executions_by_output_element({}, {"y": ["y1", "y2", "y3"], "x": ["x1", "x2"]})
    assert len(executions) == 6
    for (x_identifier, y_identifier), inputs in executions.items():
        assert inputs == {"x": x_identifier, "y": y_identifier}


@pytest.mark.parametrize("collection_linked,datasets_linked", [(True, False), (False, True), (False, False)])
def test_collection_lines_up_with_outputs_next_to_dataset_batch(collection_linked, datasets_linked):
    """The outputs have no level for the datasets, so every pass over the collection uses a single one."""
    collections_to_match = CollectionsToMatch()
    collections_to_match.add("collection", _list("c1", "c2", "c3"), linked=collection_linked)
    linked: dict[str, list[str]] = {}
    unlinked: dict[str, list[str]] = {}
    (linked if collection_linked else unlinked)["collection"] = ["c1", "c2", "c3"]
    (linked if datasets_linked else unlinked)["dataset"] = ["d1", "d2"]
    executions = build_combos({}, order_multi_input_loops(linked, unlinked, collections_to_match), nested=False)
    assert [(inputs["dataset"], inputs["collection"]) for inputs in executions] == [
        ("d1", "c1"),
        ("d1", "c2"),
        ("d1", "c3"),
        ("d2", "c1"),
        ("d2", "c2"),
        ("d2", "c3"),
    ]


def test_order_of_dataset_batches_without_collections():
    """Without collections, unlinked inputs vary fastest and keep the order of the tool."""
    loops = order_multi_input_loops({"b": [1, 2]}, {"z": [3, 4], "a": [5]}, CollectionsToMatch())
    assert build_combos({}, loops, nested=False) == [
        {"b": 1, "z": 3, "a": 5},
        {"b": 1, "z": 4, "a": 5},
        {"b": 2, "z": 3, "a": 5},
        {"b": 2, "z": 4, "a": 5},
    ]


def test_nested_combos_share_values_but_not_state():
    first, second = object(), object()
    template = {"repeat": [{"a": None, "b": None}], "text": "x"}
    combos = build_combos(template, [{"repeat_0|a": [first, second]}, {"repeat_0|b": [first]}], nested=True)
    assert [combo["repeat"][0]["a"] for combo in combos] == [first, second]
    assert all(combo["repeat"][0]["b"] is first and combo["text"] == "x" for combo in combos)
    assert template == {"repeat": [{"a": None, "b": None}], "text": "x"}
