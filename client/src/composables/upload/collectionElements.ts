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
 * Numbers names that come up again, as Galaxy only stores one of the elements that share a name.
 * Names that come up once stay as they are.
 *
 * @param names - The names in the order of the collection
 * @param addNumber - Adds a number to a name
 */
export function numberRepeatedNames(names: string[], addNumber: (name: string, number: number) => string): string[] {
    const taken = new Set(names);
    const counts = new Map<string, number>();
    return names.map((name) => {
        let count = counts.get(name);
        if (count === undefined) {
            counts.set(name, 0);
            return name;
        }
        let numberedName;
        do {
            count++;
            numberedName = addNumber(name, count);
        } while (taken.has(numberedName));
        counts.set(name, count);
        taken.add(numberedName);
        return numberedName;
    });
}

/** An extension of any length, as in `reads.fastqsanger.gz`. `stripExtension` leaves long ones on. */
const FILE_EXTENSION = /(\.\w+)?(\.(gz|bz2|zip|xz|bai|crai))?$/i;

/** Adds a number before the extension, which can decide the datatype: `quant.sf`, `quant_1.sf`. */
export function addNumberToFileName(name: string, number: number): string {
    return name.replace(FILE_EXTENSION, (extension) => `_${number}${extension}`);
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
        const guessedName = guessNameForPair(items[i]!, items[i + 1]!, forwardFilter, reverseFilter, true);
        names.push(guessedName || `pair_${names.length + 1}`);
    }
    if (items.length % 2 !== 0) {
        console.warn(`Skipping unpaired file at index ${items.length - 1}: ${items.at(-1)?.name}`);
    }
    return numberRepeatedNames(names, (name, number) => `${name}_${number}`);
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
