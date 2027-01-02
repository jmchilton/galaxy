import type { SampleSheetColumnDefinitions } from "@/api";
import type { SampleSheetCollectionType } from "@/api/datasetCollections";
import { MAX_WORKBOOK_SIZE } from "@/components/Collections/common/useWorkbooks";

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

function isLink(cell: string | undefined): boolean {
    return Boolean(cell?.includes("://"));
}

/**
 * How a pasted table or a dataset is read:
 * - `sheet`: by the parser of uploaded workbooks, as it has a header row or values for the sheet's own columns
 * - `rows`: as rows of links that may have an identifier
 * - `files`: as links that still have to be paired
 */
export type SampleSheetTableKind = "sheet" | "rows" | "files";

export function sampleSheetTableKind(
    table: string[][],
    collectionType: SampleSheetCollectionType,
): SampleSheetTableKind {
    const prefixTitles = WORKBOOK_PREFIX_TITLES[collectionType];
    if (!prefixTitles || !table[0]) {
        return "rows";
    }
    if (!isLink(table[0][0])) {
        // The first row doesn't start with a link, so it is a header row.
        return "sheet";
    }
    const identifierIndex = prefixTitles.length - 1;
    const isPaired = identifierIndex > 1;
    const hasMoreLinks = isPaired && table.some((row) => isLink(row[identifierIndex]));
    if (!hasMoreLinks && table.some((row) => row.slice(identifierIndex + 1).some((cell) => cell.trim()))) {
        return "sheet";
    }
    const hasPairColumn = (row: string[]) => !row[1]?.trim() || isLink(row[1]);
    const hasName = (row: string[]) => Boolean(row[2]?.trim()) && !isLink(row[2]);
    const isPairRow = (row: string[]) => row.length === 2 || (hasPairColumn(row) && hasName(row));
    return !isPaired || table.every(isPairRow) ? "rows" : "files";
}

/**
 * Whether a table has commas or semicolons between its cells, which only the workbook parser splits.
 * Links can have these characters too, so a table without a header row needs a cell for each of the sheet's own columns.
 */
export function isCommaSeparatedTable(
    text: string,
    collectionType: SampleSheetCollectionType,
    columnDefinitions: SampleSheetColumnDefinitions | undefined,
): boolean {
    const titles = sampleSheetPasteHeader(collectionType, columnDefinitions);
    const lines = text.split(/\r\n|\n|\r/).filter((line) => line.trim());
    const firstLine = lines[0];
    if (!titles || !firstLine || firstLine.includes("\t")) {
        return false;
    }
    return [",", ";"].some((separator) => {
        if (!isLink(firstLine.split(separator)[0])) {
            return firstLine.includes(separator);
        }
        return (
            Boolean(columnDefinitions?.length) && lines.every((line) => line.split(separator).length >= titles.length)
        );
    });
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
export function tableToBase64Tsv(table: string[][]): string {
    const width = table.reduce((widest, row) => Math.max(widest, row.length), 2);
    const textLength = table.reduce((length, row) => row.reduce((sum, cell) => sum + cell.length, length), 0);
    checkTableSize(textLength + table.length * width);
    const tsv = table
        .map((row) => (row.length > 0 ? [...row, ...Array(width - row.length).fill("")] : row))
        .map((row) => row.map(withClosedQuotes).join("\t"))
        .join("\n");
    return textToBase64(tsv);
}

export function textToBase64(text: string): string {
    checkTableSize(text.length);
    let binary = "";
    for (const byte of new TextEncoder().encode(text)) {
        binary += String.fromCharCode(byte);
    }
    return btoa(binary);
}
