import { describe, expect, it } from "vitest";

import type { SampleSheetColumnDefinitions } from "@/api";
import type { SampleSheetCollectionType } from "@/api/datasetCollections";

import { readSampleSheetTable, sampleSheetPasteHeader } from "./sampleSheetTable";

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

function asTsv(rows: string[][]) {
    return rows.map((row) => row.join("\t")).join("\n");
}

/** The text that the workbook parser gets for a table. */
function encodedText(text: string): string {
    const table = readSampleSheetTable(text, "sample_sheet", COLUMNS.length);
    if (table?.kind !== "sheet") {
        throw new Error(`The table is read as ${table?.kind}, not sent to the parser`);
    }
    return new TextDecoder().decode(Uint8Array.from(atob(table.encode()), (c) => c.charCodeAt(0)));
}

describe("readSampleSheetTable", () => {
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
    ] as [SampleSheetCollectionType, string[][], string][])("%s %j: %s", (collectionType, rows, expected) => {
        expect(readSampleSheetTable(asTsv(rows), collectionType, COLUMNS.length)?.kind).toBe(expected);
    });

    it("finds no table in blank text", () => {
        expect(readSampleSheetTable(" \n\t\n", "sample_sheet", 0)).toBeUndefined();
    });

    it.each([
        ["a header row", `URI,Name,Condition,Replicate\n${URI}`],
        ["semicolons", `URI;Name;Condition;Replicate\n${URI}`],
        ["no header row", `${URI},s1,wild type,1\n\n${URI},s2,mut,2`],
    ])("sends a comma-separated table as it is: %s", (_, text) => {
        expect(encodedText(text)).toBe(text);
    });

    it.each([
        ["in a sheet with own columns", `${URI},1,2,3\n${URI}`, 2],
        ["in a sheet without own columns", `${URI},1`, 0],
    ])("keeps commas in links %s", (_, text, ownColumnCount) => {
        const rows = text.split("\n").map((line) => [line]);
        expect(readSampleSheetTable(text, "sample_sheet", ownColumnCount)).toEqual({ kind: "rows", rows });
    });

    it.each([
        ["tabs", `URI\tName\tCondition, time\tReplicate`],
        ["spaces", `URI Name Condition Replicate`],
    ])("splits a table with %s", (_, header) => {
        expect(encodedText(`${header}\n${URI}`).split("\n")[1]).toBe(`${URI}\t\t\t`);
    });

    it("sends rows as UTF-8 TSV", () => {
        const tsv = `URI\tElement identifier\n${URI}\téchantillon`;
        expect(encodedText(tsv)).toBe(tsv);
    });

    it("fills up short rows but keeps blank lines", () => {
        expect(encodedText(`URI\n\n${URI} s1 treated`)).toBe(`URI\t\t\n\n${URI}\ts1\ttreated`);
    });

    it("quotes only cells with an opening quote that isn't closed", () => {
        const text = asTsv([[URI, "s1", '"wt"', '"5 mg', 'say "hi"']]);
        expect(encodedText(text)).toBe([URI, "s1", '"wt"', '"""5 mg"', 'say "hi"'].join("\t"));
    });

    it("refuses a table that is too large once its short rows are filled up", () => {
        const samples = [["URI", "Name"], ...Array.from({ length: 11_000 }, () => [URI])];
        expect(() => encodedText(asTsv(samples))).not.toThrow();
        expect(() => encodedText(asTsv([...samples, Array(1_000).fill("x")]))).toThrow("exceeds the 10MB limit");
    });
});
