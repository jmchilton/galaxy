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
    ownColumnCount: number,
): SampleSheetTable | undefined {
    // Blank lines are kept for the parser so the row numbers in an error match the text.
    const lines = rawToTable(text, { keepBlankLines: true });
    const rows = lines.filter((row) => row.length > 0);
    if (rows.length === 0) {
        return undefined;
    }
    const prefixTitles = WORKBOOK_PREFIX_TITLES[collectionType];
    if (!prefixTitles) {
        return { kind: "rows", rows };
    }
    if (isCommaSeparated(text, prefixTitles.length, ownColumnCount)) {
        return { kind: "sheet", encode: () => textToBase64(text) };
    }
    const identifierIndex = prefixTitles.length - 1;
    if (hasHeaderRowOrValues(rows, identifierIndex)) {
        return { kind: "sheet", encode: () => tableToBase64Tsv(lines) };
    }
    const isPaired = identifierIndex > 1;
    return isPaired && !rows.every(isPairRow) ? { kind: "files", links: rows.flat() } : { kind: "rows", rows };
}

/**
 * Whether a table has commas or semicolons between its cells, which only the workbook parser splits.
 * Links can have these characters too, so a table without a header row needs a cell for each of the sheet's own columns.
 */
function isCommaSeparated(text: string, prefixColumnCount: number, ownColumnCount: number): boolean {
    const lines = text.split(/\r\n|\n|\r/).filter((line) => line.trim());
    const firstLine = lines[0];
    if (!firstLine || firstLine.includes("\t")) {
        return false;
    }
    const columnCount = prefixColumnCount + ownColumnCount;
    return [",", ";"].some((separator) =>
        isLink(firstLine.split(separator)[0])
            ? ownColumnCount > 0 && lines.every((line) => line.split(separator).length >= columnCount)
            : firstLine.includes(separator),
    );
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

/** Quote a cell that starts with a quote but has no closing one, or the parser reads on until the next quote. */
function withClosedQuotes(cell: string): string {
    return cell.startsWith('"') && !/^"([^"]|"")*"$/.test(cell) ? `"${cell.replaceAll('"', '""')}"` : cell;
}

/** Refuse a table that is larger than an uploaded workbook may be, such as a dataset that isn't a sample sheet. */
function checkTableSize(size: number) {
    if (size > MAX_WORKBOOK_SIZE) {
        throw new Error("The table is too large for a sample sheet. It exceeds the 10MB limit.");
    }
}

/**
 * Encode a table as base64 TSV for the sample sheet workbook parser. Shorter rows are filled up,
 * as the parser only finds the separator if all rows have the same number of them.
 */
function tableToBase64Tsv(table: string[][]): string {
    const width = table.reduce((widest, row) => Math.max(widest, row.length), 2);
    const textLength = table.reduce((length, row) => row.reduce((sum, cell) => sum + cell.length, length), 0);
    checkTableSize(textLength + table.length * width);
    const tsv = table
        .map((row) => (row.length > 0 ? [...row, ...Array(width - row.length).fill("")] : row))
        .map((row) => row.map(withClosedQuotes).join("\t"))
        .join("\n");
    return textToBase64(tsv);
}

function textToBase64(text: string): string {
    checkTableSize(text.length);
    let binary = "";
    for (const byte of new TextEncoder().encode(text)) {
        binary += String.fromCharCode(byte);
    }
    return btoa(binary);
}
