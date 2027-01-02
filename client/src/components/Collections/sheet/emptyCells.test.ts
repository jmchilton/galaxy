import { describe, expect, it } from "vitest";

import type { SampleSheetColumnDefinition } from "@/api";

import { acceptsEmptyText, emptyOptionalValue } from "./emptyCells";
import SPECIFICATION from "./sample_sheet_empty_cells_spec.yml";

interface Case {
    doc: string;
    column: Partial<SampleSheetColumnDefinition>;
    accepts_empty_text: boolean;
}

function column(extra: Partial<SampleSheetColumnDefinition>) {
    return { name: "column", optional: true, ...extra } as SampleSheetColumnDefinition;
}

describe("empty cells of a sample sheet", () => {
    it.each(SPECIFICATION as Case[])("follows the server for $doc", (testCase) => {
        expect(acceptsEmptyText(column(testCase.column))).toBe(testCase.accepts_empty_text);
    });

    it.each(["\\Z", "(?i)a*", "(?P<name>a)*", "(a)?\\1"])(
        "has no value if the client can't read the expression %s",
        (expression) => {
            for (const negate of [true, false]) {
                const validators = [{ type: "regex", expression, negate }] as SampleSheetColumnDefinition["validators"];
                // The server accepts null in every optional column.
                expect(emptyOptionalValue(column({ type: "string", validators }))).toBeNull();
            }
        },
    );
});
