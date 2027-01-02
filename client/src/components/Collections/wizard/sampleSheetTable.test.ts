import { describe, expect, it } from "vitest";

import type { SampleSheetColumnDefinitions } from "@/api";
import type { SampleSheetCollectionType } from "@/api/datasetCollections";

import { readSampleSheetTable, sampleSheetPasteHeader } from "./sampleSheetTable";

const COLUMNS = [
    { name: "Condition", type: "string", optional: false },
    { name: "Replicate", type: "int", optional: false },
] satisfies SampleSheetColumnDefinitions;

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
    const table = readSampleSheetTable(text, "sample_sheet");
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
        expect(readSampleSheetTable(asTsv(rows), collectionType)?.kind).toBe(expected);
    });

    it("finds no table in blank text", () => {
        expect(readSampleSheetTable(" \n\t\n", "sample_sheet")).toBeUndefined();
    });

    it.each([
        ["commas", `URI,Element identifier,Condition\n${URI},s1,"wt, 24 h"`],
        ["semicolons", `URI;Element identifier;Condition\n${URI};s1;wt, 24 h`],
        ["a blank line at the top", `\nURI,Element identifier,Condition\n${URI},s1,wt`],
    ])("leaves a table with a comma-separated header row as it is: %s", (_, text) => {
        expect(encodedText(text)).toBe(text);
    });

    it("keeps commas in links", () => {
        const link = "https://example.org/stream?fields=accession,id,sequence&format=tsv";
        expect(readSampleSheetTable(`${link}\n${link} s1`, "sample_sheet")).toEqual({
            kind: "rows",
            rows: [[link], [link, "s1"]],
        });
    });

    it("does not take a comma in a title for the separator of a table with tabs", () => {
        const header = "URI\tName\tCondition, time";
        expect(encodedText(`${header}\n${URI}\ts1\t"5 mg`)).toBe(`${header}\n${URI}\ts1\t"""5 mg"`);
    });

    it("sends rows as UTF-8 TSV", () => {
        const tsv = `URI\tElement identifier\n${URI}\téchantillon`;
        expect(encodedText(tsv)).toBe(tsv);
    });

    it("splits a table at spaces and keeps its blank lines", () => {
        expect(encodedText(`URI Name\r\n\r\n${URI} s1`)).toBe(`URI\tName\n\n${URI}\ts1`);
    });

    it("quotes only cells with an opening quote that isn't closed", () => {
        const text = asTsv([
            [URI, '"wt\n""24 h"""', '"5 mg', 'say "hi"'],
            [URI, '"5 mg'],
        ]);
        expect(encodedText(text)).toBe(
            asTsv([
                [URI, '"wt\n""24 h"""', '"""5 mg"', 'say "hi"'],
                [URI, '"""5 mg"'],
            ]),
        );
    });
});
