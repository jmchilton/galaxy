type Cell = string | number | null | undefined;
type Row = Cell[];

/** A column that needs a value in every row, and what its values are called. */
interface RequiredColumn {
    column: number;
    content: string;
}

const MAX_ROWS_NAMED = 5;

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

function rowsWithEmptyCell(rows: Row[], column: number): number[] {
    return rows.flatMap((row, index) => (isEmpty(row[column]) ? [index] : []));
}

/**
 * Name rows by their position in the table. Rules can move and drop rows, and the table shows no
 * row numbers, so what `describe` knows about a row (such as its link) is added.
 */
function nameRows(rowIndexes: number[], describe: (rowIndex: number) => Cell): string {
    const names = rowIndexes.slice(0, MAX_ROWS_NAMED).map((rowIndex) => {
        const description = describe(rowIndex);
        return isEmpty(description) ? `row ${rowIndex + 1}` : `row ${rowIndex + 1} (${description})`;
    });
    const unnamedCount = rowIndexes.length - names.length;
    return names.join(", ") + (unnamedCount > 0 ? ` and ${unnamedCount} more` : "");
}

/** Say where the required columns have empty cells, and what to do about it. */
export function describeEmptyCells(
    rows: Row[],
    requiredColumns: RequiredColumn[],
    {
        colHeaders,
        hasPairs,
        describeRow,
    }: { colHeaders: string[]; hasPairs: boolean; describeRow: (rowIndex: number) => Cell },
): string[] {
    const messages = requiredColumns.flatMap(({ column, content }) => {
        const emptyRows = rowsWithEmptyCell(rows, column);
        const name = `Column ${colHeaders[column]}`;
        if (emptyRows.length === 0) {
            return [];
        }
        if (emptyRows.length === rows.length) {
            return `${name} has no ${content}s. Add them to your data, or change or remove the definition that uses this column.`;
        }
        const problem = `${name} has no ${content} in ${nameRows(emptyRows, describeRow)}. Add the missing ${content}s to your data`;
        return hasPairs
            ? `${problem}. Filtering out these rows can leave incomplete pairs.`
            : `${problem} or filter out these rows.`;
    });
    // Two definitions can use the same column, a new one starts with the first.
    return [...new Set(messages)];
}
