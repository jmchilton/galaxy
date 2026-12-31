from sqlalchemy import event

from galaxy import model
from galaxy.model.dataset_collections.structure import get_structure
from galaxy.model.dataset_collections.type_description import CollectionTypeDescriptionFactory
from galaxy.model.mapping import init


def _persist_list_of_pairs(session, size: int) -> int:
    collection = model.DatasetCollection(collection_type="list:paired", populated=False)
    for index in range(size):
        pair = model.DatasetCollection(collection_type="paired", populated=False)
        for pair_index, identifier in enumerate(("forward", "reverse")):
            model.DatasetCollectionElement(
                collection=pair,
                element=model.DatasetCollectionElement.UNINITIALIZED_ELEMENT,
                element_index=pair_index,
                element_identifier=identifier,
            )
        model.DatasetCollectionElement(
            collection=collection, element=pair, element_index=index, element_identifier=f"pair{index}"
        )
    session.add(collection)
    session.commit()
    return collection.id


def test_walk_collections_loads_outer_elements_once_per_child_collection():
    mapping = init("/tmp", "sqlite:///:memory:", create_tables=True)
    session = mapping.session
    collection = session.get(model.DatasetCollection, _persist_list_of_pairs(session, 5))
    structure = get_structure(collection, CollectionTypeDescriptionFactory().for_collection_type("list:paired"))
    session.expire_all()
    queries = []
    event.listen(mapping.engine, "before_cursor_execute", lambda *args: queries.append(args[2]))
    leaves = 0
    for _elements in structure.walk_collections({"input": collection}):
        leaves += 1
        # Creating the job of an execution can commit, which expires every loaded collection.
        session.commit()
    assert leaves == 10
    # 4 to reach a pair from the outer list, 2 more to reach its second dataset
    assert len(queries) == 5 * 6
