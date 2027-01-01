type Cell = string | number | null | undefined;
type Row = Cell[];

function isEmpty(cell: Cell) {
    return String(cell ?? "").trim() === "";
}

/**
 * Give all rows the same number of cells, so that rules add their columns in the same place. Cells
 * that are missing or have only spaces become "", which the filter on emptiness looks for.
 */
export function normalizeRows(rows: Row[]): Row[] {
    const width = rows.reduce((longest, row) => Math.max(longest, row.length), 0);
    return rows.map((row) => Array.from({ length: width }, (_, column) => (isEmpty(row[column]) ? "" : row[column])));
}
