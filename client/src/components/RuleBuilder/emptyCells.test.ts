import { describeEmptyCells } from "./emptyCells";

const COLUMN_A = { column: 0, content: "link" };
const COLUMN_B = { column: 1, content: "identifier" };

function describeCells(rows: string[][], requiredColumns = [COLUMN_A, COLUMN_B], hasPairs = false) {
    return describeEmptyCells(rows, requiredColumns, {
        colHeaders: ["A", "B"],
        hasPairs,
        describeRow: (rowIndex) => rows[rowIndex]?.[0],
    });
}

describe("describeEmptyCells", () => {
    it("says nothing about filled columns or an empty table", () => {
        expect(describeCells([["link1", "s1"]])).toEqual([]);
        expect(describeCells([])).toEqual([]);
    });

    it("names the rows", () => {
        const rows = [
            ["link1", "s1"],
            ["link2", " "],
            ["", "s3"],
        ];
        expect(describeCells(rows)).toEqual([
            "Column A has no link in row 3. Add the missing links to your data or filter out these rows.",
            "Column B has no identifier in row 2 (link2). Add the missing identifiers to your data or filter out these rows.",
        ]);
    });

    it("warns about incomplete pairs, whichever cell of the row is empty", () => {
        const rows = [
            ["link1", "s1"],
            ["link2", ""],
        ];
        expect(describeCells(rows, [COLUMN_B], true)).toEqual([
            "Column B has no identifier in row 2 (link2). Add the missing identifiers to your data. Filtering out these rows can leave incomplete pairs.",
        ]);
    });

    it("doesn't suggest to filter out every row", () => {
        const rows = [
            ["link1", ""],
            ["link2", ""],
        ];
        expect(describeCells(rows)).toEqual([
            "Column B has no identifiers. Add them to your data, or change or remove the definition that uses this column.",
        ]);
    });

    it("reports a column once if two definitions use it for the same", () => {
        const rows = [
            ["", "s1"],
            ["link2", "s2"],
        ];
        expect(describeCells(rows, [COLUMN_A, COLUMN_A])).toHaveLength(1);
    });

    it("counts the rows it doesn't name", () => {
        const rows = [["link1", "s1"], ...Array.from({ length: 7 }, (_, index) => [`link${index + 2}`, ""])];
        expect(describeCells(rows)).toEqual([expect.stringContaining("row 6 (link6) and 2 more.")]);
    });
});
