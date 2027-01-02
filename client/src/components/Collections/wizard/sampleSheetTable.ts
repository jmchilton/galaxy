import type { SampleSheetColumnDefinitions } from "@/api";
import type { SampleSheetCollectionType } from "@/api/datasetCollections";
import { MAX_WORKBOOK_SIZE } from "@/components/Collections/common/useWorkbooks";
import { rawToTable } from "@/components/Collections/tables";

/**
 * Leading column titles of the downloadable sample sheet workbook, so a copied header matches a filled-in template.
 * Keep in step with `prefix_columns` in lib/galaxy/model/dataset_collections/types/sample_sheet_workbook.py.
 */
const WORKBOOK_PREFIX_TITLES: Partial<Record<SampleSheetCollectionType, string[]>> = {
    sample_sheet: ["URI", "Element identifier"],
    "sample_sheet:paired": ["URI 1 (forward)", "URI 2 (reverse)", "Element identifier"],
    "sample_sheet:paired_or_unpaired": [
        "URI 1 (forward if paired)",
        "URI 2 (optional - reverse if paired)",
        "Element identifier",
    ],
};

export function sampleSheetPasteHeader(
    collectionType: SampleSheetCollectionType,
    columnDefinitions: SampleSheetColumnDefinitions | undefined,
): string[] | undefined {
    const prefixTitles = WORKBOOK_PREFIX_TITLES[collectionType];
    if (!prefixTitles) {
        return undefined;
    }
    return [...prefixTitles, ...(columnDefinitions ?? []).map((column) => column.name)];
}

/** Keep in step with `_is_link` in sample_sheet_workbook.py, which decides whether a table that is sent has a header row. */
function isLink(cell: string | undefined): boolean {
    return Boolean(cell?.includes("://"));
}

/**
 * A pasted table or a dataset, by how the sheet is filled from it:
 * - `sheet`: by the parser of uploaded workbooks, as it has a header row or values for the sheet's own columns.
 *   `encode` gives what to send, and throws if that is too large.
 * - `rows`: from its rows of links that may have an identifier
 * - `files`: from its links once they are paired
 */
export type SampleSheetTable =
    | { kind: "sheet"; encode: () => string }
    | { kind: "rows"; rows: string[][] }
    | { kind: "files"; links: string[] };

/** Returns undefined for a text without a table. */
export function readSampleSheetTable(
    text: string,
    collectionType: SampleSheetCollectionType,
): SampleSheetTable | undefined {
    const rows = rawToTable(text);
    if (rows.length === 0) {
        return undefined;
    }
    const prefixTitles = WORKBOOK_PREFIX_TITLES[collectionType];
    if (!prefixTitles) {
        return { kind: "rows", rows };
    }
    if (hasCommaSeparatedHeaderRow(text)) {
        return { kind: "sheet", encode: () => textToBase64(text) };
    }
    const identifierIndex = prefixTitles.length - 1;
    if (hasHeaderRowOrValues(rows, identifierIndex)) {
        return { kind: "sheet", encode: () => textToBase64(toTsv(text)) };
    }
    const isPaired = identifierIndex > 1;
    return isPaired && !rows.every(isPairRow) ? { kind: "files", links: rows.flat() } : { kind: "rows", rows };
}

/**
 * Whether the header row has commas or semicolons between its titles, which only the workbook parser splits.
 * Without a header row they can't be told from commas in links, so such a table is read as a list of links.
 */
function hasCommaSeparatedHeaderRow(text: string): boolean {
    const firstLine = text.trimStart().split(/[\r\n]/)[0] ?? "";
    const firstCell = firstLine.split(/[\t,;]/)[0];
    return !isLink(firstCell) && !firstLine.includes("\t") && /[,;]/.test(firstLine);
}

function hasHeaderRowOrValues(rows: string[][], identifierIndex: number): boolean {
    if (!isLink(rows[0]?.[0])) {
        return true;
    }
    // Rows with more links than the sheet has columns for are lists of files.
    const isListOfFiles = identifierIndex > 1 && rows.some((row) => isLink(row[identifierIndex]));
    return !isListOfFiles && rows.some((row) => row.slice(identifierIndex + 1).some((cell) => cell.trim()));
}

/** Whether a row holds the links of one pair, or one link if it has a name, and not just any links. */
function isPairRow(row: string[]): boolean {
    const [, secondLink, name] = row;
    const hasPairColumn = !secondLink?.trim() || isLink(secondLink);
    const hasName = Boolean(name?.trim()) && !isLink(name);
    return row.length === 2 || (hasPairColumn && hasName);
}

/** Write a table as tab-separated text for the workbook parser. */
function toTsv(text: string): string {
    // Blank lines are kept so the row numbers in an error match the text.
    const tsv = rawToTable(text, { keepBlankLines: true })
        .map((row) => row.join("\t"))
        .join("\n");
    // A cell in quotes can have line breaks. A cell with an opening quote only is quoted as a whole,
    // or the parser reads on until the next quote.
    return tsv.replace(
        /(^|[\t\n])(?:("[^"]*(?:""[^"]*)*"(?=[\t\n]|$))|("[^\t\n]*))/g,
        (_, separator: string, quoted: string | undefined, unclosed: string | undefined) =>
            separator + (quoted ?? `"${unclosed?.replaceAll('"', '""')}"`),
    );
}

/** Throws for a text that is larger than an uploaded workbook may be, such as a dataset that isn't a sample sheet. */
function textToBase64(text: string): string {
    if (text.length > MAX_WORKBOOK_SIZE) {
        throw new Error("The table is too large for a sample sheet. It exceeds the 10MB limit.");
    }
    let binary = "";
    for (const byte of new TextEncoder().encode(text)) {
        binary += String.fromCharCode(byte);
    }
    return btoa(binary);
}
