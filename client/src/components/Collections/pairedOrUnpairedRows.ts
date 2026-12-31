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
    const outerIdentifiers: Record<string, RowT[]> = {};
    for (const row of rows) {
        const outerIdentifier = row.outerIdentifier || "";
        if (!(outerIdentifier in outerIdentifiers)) {
            outerIdentifiers[outerIdentifier] = [];
        }
        outerIdentifiers[outerIdentifier]?.push(row);
    }
    const listIdentifiers: CollectionElementIdentifier[] = [];
    for (const outerIdentifier of Object.keys(outerIdentifiers)) {
        const outerIdentifierElements = [];
        for (const innerRowData of outerIdentifiers[outerIdentifier] ?? []) {
            const unpaired = unpairedDataset(innerRowData);
            const innerElement = {
                name: innerRowData.identifier,
                id: unpaired.id as string,
                src: ("src" in unpaired ? unpaired.src : "hda") as CollectionSourceType,
            };
            outerIdentifierElements.push(innerElement);
        }

        listIdentifiers.push({
            collection_type: "list",
            src: "new_collection" as CollectionSourceType,
            name: outerIdentifier,
            element_identifiers: outerIdentifierElements,
        });
    }

    return listIdentifiers;
}

/** The elements of a list of pairs. A list:paired leaves out the rows that are still unpaired. */
export function pairedListIdentifiers(
    rows: RowT[],
    collectionType: SupportedPairedOrPairedBuilderCollectionTypes,
): CollectionElementIdentifier[] {
    const strictPairs = collectionType.endsWith(":paired");
    if (strictPairs) {
        rows = rows.filter((value) => !("unpaired" in value.datasets));
    }
    return rows.map((v) => {
        const isPaired = "forward" in v.datasets;
        function toElementIdentifierObject(
            collectionType: "paired" | "paired_or_unpaired",
            identifiers: CollectionElementIdentifier[],
        ) {
            return {
                collection_type: collectionType,
                src: "new_collection" as CollectionSourceType,
                name: v.identifier as string,
                element_identifiers: identifiers,
            };
        }
        if (isPaired) {
            const pair = v.datasets as GenericPair<HistoryItemSummary>;
            const identifiers: CollectionElementIdentifier[] = [
                {
                    name: "forward",
                    id: pair.forward.id as string,
                    src: ("src" in pair.forward ? pair.forward.src : "hda") as CollectionSourceType,
                },
                {
                    name: "reverse",
                    id: pair.reverse.id as string,
                    src: ("src" in pair.reverse ? pair.reverse.src : "hda") as CollectionSourceType,
                },
            ];
            return toElementIdentifierObject(
                collectionType == "list:paired" ? "paired" : "paired_or_unpaired",
                identifiers,
            );
        } else {
            const unpaired = unpairedDataset(v);
            const identifiers = [
                {
                    name: "unpaired",
                    id: unpaired.id as string,
                    src: ("src" in unpaired ? unpaired.src : "hda") as CollectionSourceType,
                },
            ];
            return toElementIdentifierObject(strictPairs ? "paired" : "paired_or_unpaired", identifiers);
        }
    });
}

function unpairedDataset(row: RowT): HistoryItemSummary {
    if ("unpaired" in row.datasets) {
        return row.datasets.unpaired;
    } else {
        throw Error("Unknown data encountered, logic bug in Galaxy's client.");
    }
}
