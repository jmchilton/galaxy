/** The rows of a table that go into the same innermost collection, such as a list or a pair. */
export interface RowGroup {
    /** What leads to the collection: the values of the path columns, from the outside in. */
    path: string[];
    /** The index of each row, and what identifies its file in the collection. */
    files: { row: number; identifier: string }[];
}

/** Group the rows whose path columns have the same values, in the order in which they first appear. */
export function groupRows(rows: unknown[][], pathColumns: number[], identifierColumn: number): RowGroup[] {
    const groups = new Map<string, RowGroup>();
    rows.forEach((cells, row) => {
        const path = pathColumns.map((column) => String(cells[column]));
        const key = JSON.stringify(path);
        const group = groups.get(key) ?? { path, files: [] };
        group.files.push({ row, identifier: String(cells[identifierColumn]) });
        groups.set(key, group);
    });
    return [...groups.values()];
}
