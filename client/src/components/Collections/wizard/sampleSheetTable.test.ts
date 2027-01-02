import { describe, expect, it } from "vitest";

import type { SampleSheetColumnDefinitions } from "@/api";

import { isSampleSheetTable, sampleSheetPasteHeader, tableToBase64Tsv } from "./sampleSheetTable";

const COLUMNS: SampleSheetColumnDefinitions = [
    { name: "Condition", type: "string", optional: false },
    { name: "Replicate", type: "int", optional: false },
];

const URI = "https://example.org/s1_R1.fastq.gz";

describe("sampleSheetPasteHeader", () => {
    it("follows the workbook template's columns", () => {
        expect(sampleSheetPasteHeader("sample_sheet:paired", COLUMNS)).toEqual([
            "URI 1 (forward)",
            "URI 2 (reverse)",
            "Element identifier",
            "Condition",
            "Replicate",
        ]);
        expect(sampleSheetPasteHeader("sample_sheet", COLUMNS)).toEqual([
            "URI",
            "Element identifier",
            "Condition",
            "Replicate",
        ]);
        expect(sampleSheetPasteHeader("sample_sheet:record", COLUMNS)).toBeUndefined();
    });
});

describe("isSampleSheetTable", () => {
    it.each([
        ["sample_sheet", [[URI]], false],
        ["sample_sheet", [[URI, "s1"]], false],
        ["sample_sheet", [[URI, "s1", " "]], false],
        [
            "sample_sheet",
            [
                [URI, "s1"],
                [URI, "s2", "treated"],
            ],
            true,
        ],
        ["sample_sheet", [["URI"], [URI]], true],
        ["sample_sheet:paired", [[URI, URI]], false],
        ["sample_sheet:paired", [[URI, URI, "s1"]], false],
        ["sample_sheet:paired", [[URI, URI, URI, URI]], false],
        ["sample_sheet:paired", [[URI, URI, "s1", "treated"]], true],
        ["sample_sheet:paired", [[URI, URI, "", "treated"]], true],
        ["sample_sheet:paired_or_unpaired", [[URI, "", "s1", "treated"]], true],
        ["sample_sheet:record", [["URI"], [URI]], false],
    ] as const)("%s %j: %s", (collectionType, table, expected) => {
        expect(isSampleSheetTable(table as unknown as string[][], collectionType)).toBe(expected);
    });
});

describe("tableToBase64Tsv", () => {
    it("encodes rows as UTF-8 TSV", () => {
        const encoded = tableToBase64Tsv([
            ["URI", "Element identifier"],
            [URI, "échantillon"],
        ]);
        const decoded = new TextDecoder().decode(Uint8Array.from(atob(encoded), (c) => c.charCodeAt(0)));
        expect(decoded).toBe(`URI\tElement identifier\n${URI}\téchantillon`);
    });

    it("fills up short rows but keeps blank lines", () => {
        const table = [["URI"], [], [URI, "s1", "treated"]];
        expect(atob(tableToBase64Tsv(table))).toBe(`URI\t\t\n\n${URI}\ts1\ttreated`);
    });
});
