from unittest.mock import Mock

from galaxy_test.base.populators import (
    CwlToolRun,
    DatasetPopulator,
)


def test_completed_cwl_collection_does_not_poll_history_per_element(mocker):
    interactor = Mock()
    populator = DatasetPopulator(interactor)
    wait_for_history = mocker.patch.object(populator, "wait_for_history")
    run_response = Mock()
    run_response.json.return_value = {"outputs": [], "output_collections": [{"id": "c", "output_name": "out"}]}
    run = CwlToolRun(populator, "h", run_response)

    datasets = [
        {"id": str(i), "history_content_type": "dataset", "file_ext": "txt", "name": f"output {i}"} for i in range(2)
    ]
    collection = {
        "history_content_type": "dataset_collection",
        "collection_type": "list",
        "elements": [{"object": dataset} for dataset in datasets],
    }
    responses = {"dataset_collections/c": collection}
    for dataset in datasets:
        dataset_id = dataset["id"]
        responses[f"datasets/{dataset_id}"] = dict(dataset, created_from_basename=f"{dataset_id}.txt")
        responses[f"{dataset_id}/extra_files"] = []

    def get(route, **kwds):
        path = route.removeprefix("histories/h/contents/")
        response = Mock(status_code=200, content=b"hello")
        if not path.endswith("/display"):
            response.json.return_value = responses[path]
        return response

    interactor.get.side_effect = get
    outputs = run.get_output_as_object("out")
    assert [output["basename"] for output in outputs] == ["0.txt", "1.txt"]
    assert [output["size"] for output in outputs] == [5, 5]
    wait_for_history.assert_not_called()
