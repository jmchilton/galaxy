import type { components, HistoryItemSummary } from "@/api";

import type { GenericPair } from "./common/buildCollectionModal";
import type { SupportedPairedOrPairedBuilderCollectionTypes } from "./common/useCollectionCreator";

type CollectionElementIdentifier = components["schemas"]["CollectionElementIdentifier"];
type CollectionSourceType = components["schemas"]["CollectionSourceType"];

export type StatusType = "ok" | "duplicate" | "requires_pairing";

export type UnpairedDataset = { unpaired: HistoryItemSummary };

/** A row of the paired or unpaired list builder's grid. */
export interface RowT {
    id: string;
    datasets: GenericPair<HistoryItemSummary> | UnpairedDataset;
    identifier: string;
    outerIdentifier?: string;
    status: StatusType;
}

/** The elements of a list:list: one inner list for each outer identifier. */
export function flatListIdentifiers(rows: RowT[]): CollectionElementIdentifier[] {
    const rowsByOuterIdentifier: Record<string, RowT[]> = {};
    for (const row of rows) {
        (rowsByOuterIdentifier[row.outerIdentifier || ""] ??= []).push(row);
    }
    return Object.entries(rowsByOuterIdentifier).map(([outerIdentifier, innerRows]) =>
        newCollection(
            "list",
            outerIdentifier,
            innerRows.map((row) => datasetElement(row.identifier, unpairedDataset(row))),
        ),
    );
}

/** The elements of a list of pairs. A list:paired leaves out the rows that are still unpaired. */
export function pairedListIdentifiers(
    rows: RowT[],
    collectionType: SupportedPairedOrPairedBuilderCollectionTypes,
): CollectionElementIdentifier[] {
    const strictPairs = collectionType.endsWith(":paired");
    const elementType = collectionType == "list:paired" ? "paired" : "paired_or_unpaired";
    return rows
        .filter((row) => !(strictPairs && "unpaired" in row.datasets))
        .map(({ identifier, datasets }) =>
            newCollection(
                elementType,
                identifier,
                "forward" in datasets
                    ? [datasetElement("forward", datasets.forward), datasetElement("reverse", datasets.reverse)]
                    : [datasetElement("unpaired", datasets.unpaired)],
            ),
        );
}

function newCollection(
    collectionType: string,
    name: string,
    elements: CollectionElementIdentifier[],
): CollectionElementIdentifier {
    return { collection_type: collectionType, src: "new_collection", name, element_identifiers: elements };
}

/** A dataset from the history's selection says where it came from; any other is in the history. */
function datasetElement(name: string, dataset: HistoryItemSummary): CollectionElementIdentifier {
    return { name, id: dataset.id, src: "src" in dataset ? (dataset.src as CollectionSourceType) : "hda" };
}

function unpairedDataset(row: RowT): HistoryItemSummary {
    if ("unpaired" in row.datasets) {
        return row.datasets.unpaired;
    } else {
        throw Error("Unknown data encountered, logic bug in Galaxy's client.");
    }
}
