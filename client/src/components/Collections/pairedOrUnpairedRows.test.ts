import { describe, expect, it } from "vitest";

import type { HDASummary, HistoryItemSummary } from "@/api";

import { flatListIdentifiers, pairedListIdentifiers, type RowT } from "./pairedOrUnpairedRows";

function dataset(id: string): HDASummary {
    return { id, name: `${id}.fastq` } as HDASummary;
}

/** A dataset as the history's selection hands it over, which says where it came from. */
function datasetFrom(id: string, src: string): HistoryItemSummary {
    return { ...dataset(id), src } as unknown as HistoryItemSummary;
}

function pairRow(identifier: string, forward: HistoryItemSummary, reverse: HistoryItemSummary): RowT {
    return { id: `pair:${identifier}`, identifier, datasets: { forward, reverse, name: identifier }, status: "ok" };
}

function unpairedRow(identifier: string, unpaired: HistoryItemSummary, outerIdentifier?: string): RowT {
    return { id: `single:${identifier}`, identifier, outerIdentifier, datasets: { unpaired }, status: "ok" };
}

describe("flatListIdentifiers", () => {
    it("builds one inner list for each outer identifier, in the order the identifiers first appear", () => {
        const rows = [
            unpairedRow("a", dataset("1"), "outer1"),
            unpairedRow("b", dataset("2"), "outer2"),
            unpairedRow("c", datasetFrom("3", "ldda"), "outer1"),
        ];
        expect(flatListIdentifiers(rows)).toEqual([
            {
                collection_type: "list",
                src: "new_collection",
                name: "outer1",
                element_identifiers: [
                    { name: "a", id: "1", src: "hda" },
                    { name: "c", id: "3", src: "ldda" },
                ],
            },
            {
                collection_type: "list",
                src: "new_collection",
                name: "outer2",
                element_identifiers: [{ name: "b", id: "2", src: "hda" }],
            },
        ]);
    });

    it("puts rows with no outer identifier in a list with an empty name", () => {
        expect(flatListIdentifiers([unpairedRow("a", dataset("1"))])).toEqual([
            {
                collection_type: "list",
                src: "new_collection",
                name: "",
                element_identifiers: [{ name: "a", id: "1", src: "hda" }],
            },
        ]);
    });

    it("refuses a row that holds a pair", () => {
        expect(() => flatListIdentifiers([pairRow("sample", dataset("1"), dataset("2"))])).toThrow();
    });
});

describe("pairedListIdentifiers", () => {
    const rows = [
        pairRow("sample", dataset("1"), datasetFrom("2", "ldda")),
        unpairedRow("leftover", dataset("3")),
        unpairedRow("library", datasetFrom("4", "ldda")),
    ];

    it("builds a list:paired from the pairs alone", () => {
        expect(pairedListIdentifiers(rows, "list:paired")).toEqual([
            {
                collection_type: "paired",
                src: "new_collection",
                name: "sample",
                element_identifiers: [
                    { name: "forward", id: "1", src: "hda" },
                    { name: "reverse", id: "2", src: "ldda" },
                ],
            },
        ]);
    });

    it("builds a list:paired_or_unpaired from every row", () => {
        expect(pairedListIdentifiers(rows, "list:paired_or_unpaired")).toEqual([
            {
                collection_type: "paired_or_unpaired",
                src: "new_collection",
                name: "sample",
                element_identifiers: [
                    { name: "forward", id: "1", src: "hda" },
                    { name: "reverse", id: "2", src: "ldda" },
                ],
            },
            {
                collection_type: "paired_or_unpaired",
                src: "new_collection",
                name: "leftover",
                element_identifiers: [{ name: "unpaired", id: "3", src: "hda" }],
            },
            {
                collection_type: "paired_or_unpaired",
                src: "new_collection",
                name: "library",
                element_identifiers: [{ name: "unpaired", id: "4", src: "ldda" }],
            },
        ]);
    });
});
