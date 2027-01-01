import type { CollectionElementIdentifiers } from "@/api";
import {
    COMMON_FILTERS,
    DEFAULT_FILTER,
    guessInitialFilterType,
    guessNameForPair,
} from "@/components/Collections/pairing";

import type { SupportedCollectionType } from "./collectionTypes";

interface CollectionUploadItem {
    name: string;
}

/**
 * Names the pairs that consecutive items form in a list of pairs. Each name is different.
 * Uses the shared pairing abstractions from @/components/Collections/pairing for
 * pair name extraction (synchronized with the backend via auto_pairing_spec.yml).
 *
 * @param items - The items in the order of the collection, a last one without a partner is skipped
 * @returns One name for each pair: the first is for items 0 and 1, the second for items 2 and 3
 */
export function getPairNames(items: CollectionUploadItem[]): string[] {
    // Use the shared filter detection to determine forward/reverse naming convention
    const filterType = guessInitialFilterType(items) ?? DEFAULT_FILTER;
    const [forwardFilter, reverseFilter] = COMMON_FILTERS[filterType];

    const names: string[] = [];
    for (let i = 0; i + 1 < items.length; i += 2) {
        const baseName =
            guessNameForPair(items[i]!, items[i + 1]!, forwardFilter, reverseFilter, true) ||
            `pair_${names.length + 1}`;
        let name = baseName;
        for (let number = 1; names.includes(name); number++) {
            name = `${baseName}_${number}`;
        }
        names.push(name);
    }
    if (items.length % 2 !== 0) {
        console.warn(`Skipping unpaired file at index ${items.length - 1}: ${items.at(-1)?.name}`);
    }
    return names;
}

/**
 * Builds collection element identifiers based on collection type.
 *
 * @param items - Upload items with dataset IDs
 * @param datasetIds - Array of created dataset IDs (in upload order)
 * @param collectionType - Type of collection to create
 * @returns Collection element identifiers ready for API
 */
export function buildCollectionElements(
    items: CollectionUploadItem[],
    datasetIds: string[],
    collectionType: SupportedCollectionType,
): CollectionElementIdentifiers {
    if (collectionType === "list") {
        // Simple list: one element per dataset
        return items.map((item, index) => ({
            name: item.name || `element_${index + 1}`,
            src: "hda" as const,
            id: datasetIds[index],
        }));
    }
    // List of pairs: group consecutive files into pairs
    return getPairNames(items).map((name, index) => ({
        collection_type: "paired",
        src: "new_collection" as const,
        name,
        element_identifiers: [
            { name: "forward", src: "hda" as const, id: datasetIds[2 * index] },
            { name: "reverse", src: "hda" as const, id: datasetIds[2 * index + 1] },
        ],
    }));
}
