import { describe, expect, it } from "vitest";

import type { SampleSheetColumnDefinition } from "@/api";

import { initialValue } from "./workbooks";

function column(type: SampleSheetColumnDefinition["type"], extra: Partial<SampleSheetColumnDefinition> = {}) {
    return { name: "column", type, optional: true, ...extra } as SampleSheetColumnDefinition;
}

describe("initialValue", () => {
    it.each([
        ["int", 0],
        ["float", 0],
        ["boolean", false],
        ["string", ""],
        ["element_identifier", ""],
    ] as const)("starts a required %s cell as %j", (type, expected) => {
        expect(initialValue(column(type, { optional: false }))).toBe(expected);
    });

    it.each([
        ["int", null],
        ["float", null],
        ["boolean", false],
        ["string", ""],
    ] as const)("starts an optional %s cell as %j", (type, expected) => {
        expect(initialValue(column(type))).toBe(expected);
    });

    it.each([
        ["int", 0],
        ["boolean", true],
        ["boolean", null],
        ["string", "treated"],
        ["string", null],
    ] as const)("starts a %s cell with the column's default %j", (type, default_value) => {
        expect(initialValue(column(type, { default_value }))).toBe(default_value);
    });

    // The workflow editor stores the default "" for each new text column.
    it.each([undefined, ""])(
        "starts an optional cell without a value if the column refuses empty text",
        (default_value) => {
            expect(initialValue(column("element_identifier", { default_value }))).toBeNull();
            expect(initialValue(column("string", { default_value, restrictions: ["a"] }))).toBeNull();
            expect(initialValue(column("string", { default_value, restrictions: ["", "a"] }))).toBe("");
            expect(initialValue(column("string", { default_value, optional: false, restrictions: ["a"] }))).toBe("");
        },
    );
});
