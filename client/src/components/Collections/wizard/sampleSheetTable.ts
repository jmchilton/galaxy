import type { SampleSheetColumnDefinitions } from "@/api";
import type { SampleSheetCollectionType } from "@/api/datasetCollections";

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
 * Whether a pasted table or a dataset holds more than links and identifiers, and is read by the parser of uploaded
 * workbooks: it has a header row, as its first cell isn't a link, or values for the sheet's own columns.
 */
export function isSampleSheetTable(table: string[][], collectionType: SampleSheetCollectionType): boolean {
    const prefixTitles = WORKBOOK_PREFIX_TITLES[collectionType];
    if (!prefixTitles || !table[0]) {
        return false;
    }
    if (!isLink(table[0][0])) {
        return true;
    }
    const identifierIndex = prefixTitles.length - 1;
    // More links than a pair has are files for the automatic pairing.
    const isListOfFiles = identifierIndex > 1 && table.some((row) => isLink(row[identifierIndex]));
    return !isListOfFiles && table.some((row) => row.slice(identifierIndex + 1).some((cell) => cell.trim()));
}

/**
 * Encode a table as base64 TSV for the sample sheet workbook parser. Shorter rows are filled up,
 * as the parser only finds the separator if all rows have the same number of them.
 */
export function tableToBase64Tsv(table: string[][]): string {
    const width = table.reduce((widest, row) => Math.max(widest, row.length), 2);
    const tsv = table
        .map((row) => (row.length > 0 ? [...row, ...Array(width - row.length).fill("")] : row).join("\t"))
        .join("\n");
    let binary = "";
    for (const byte of new TextEncoder().encode(tsv)) {
        binary += String.fromCharCode(byte);
    }
    return btoa(binary);
}
