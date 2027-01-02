import { describe, expect, it } from "vitest";

import type { SampleSheetColumnDefinitions } from "@/api";
import type { SampleSheetCollectionType } from "@/api/datasetCollections";

import {
    isCommaSeparatedTable,
    sampleSheetPasteHeader,
    sampleSheetTableKind,
    tableToBase64Tsv,
} from "./sampleSheetTable";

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

describe("sampleSheetTableKind", () => {
    const S3 = "s3://bucket/s1_R1.fastq.gz";

    it.each([
        ["sample_sheet", [[URI]], "rows"],
        ["sample_sheet", [[URI, "s1", " "]], "rows"],
        [
            "sample_sheet",
            [
                [URI, "s1"],
                [URI, "s2", "treated"],
            ],
            "sheet",
        ],
        ["sample_sheet", [["URI"], [URI]], "sheet"],
        ["sample_sheet:paired", [[URI, URI]], "rows"],
        ["sample_sheet:paired", [[URI, URI, "s1"]], "rows"],
        ["sample_sheet:paired", [[URI, URI, ""]], "files"],
        ["sample_sheet:paired", [[URI], [URI]], "files"],
        ["sample_sheet:paired", [[S3, S3, S3, S3]], "files"],
        ["sample_sheet:paired", [[URI, "s1", "treated"]], "files"],
        ["sample_sheet:paired", [[URI, URI, "s1", "treated"]], "sheet"],
        ["sample_sheet:paired", [[URI, URI, "", "treated"]], "sheet"],
        ["sample_sheet:paired_or_unpaired", [[URI, "", "s1"]], "rows"],
        ["sample_sheet:paired_or_unpaired", [[URI, "", "s1", "treated"]], "sheet"],
    ] as [SampleSheetCollectionType, string[][], string][])("%s %j: %s", (collectionType, table, expected) => {
        expect(sampleSheetTableKind(table, collectionType)).toBe(expected);
    });
});

describe("isCommaSeparatedTable", () => {
    it.each([
        ["a header row", `URI,Name,Condition,Replicate\n${URI}`, COLUMNS, true],
        ["semicolons", `URI;Name;Condition;Replicate\n${URI}`, COLUMNS, true],
        ["no header row", `${URI},s1,wild type,1\n\n${URI},s2,mut,2`, COLUMNS, true],
        ["links with commas", `${URI},1,2,3\n${URI}`, COLUMNS, false],
        ["links with commas in a sheet without own columns", `${URI},1`, [], false],
        ["tabs", `URI\tName\tCondition, time\tReplicate`, COLUMNS, false],
        ["spaces", `URI Name Condition Replicate`, COLUMNS, false],
    ] as [string, string, SampleSheetColumnDefinitions, boolean][])("%s", (_, text, columns, expected) => {
        expect(isCommaSeparatedTable(text, "sample_sheet", columns)).toBe(expected);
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

    it("quotes only cells with an opening quote that isn't closed", () => {
        const table = [[URI, "s1", '"wt"', '"5 mg', 'say "hi"']];
        expect(atob(tableToBase64Tsv(table))).toBe([URI, "s1", '"wt"', '"""5 mg"', 'say "hi"'].join("\t"));
    });

    it("refuses a table that is too large once its short rows are filled up", () => {
        const samples = Array.from({ length: 11_000 }, () => [URI]);
        expect(() => tableToBase64Tsv(samples)).not.toThrow();
        expect(() => tableToBase64Tsv([...samples, Array(1_000).fill("x")])).toThrow("exceeds the 10MB limit");
    });
});
