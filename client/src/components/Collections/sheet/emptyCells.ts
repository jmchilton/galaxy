import type { SampleSheetColumnDefinition } from "@/api";

type Validator = NonNullable<SampleSheetColumnDefinition["validators"]>[number];

/**
 * Whether empty text is a valid value of a column, as it is in most columns for text.
 *
 * Keep in step with `accepts_empty_text` in lib/galaxy/model/dataset_collections/types/sample_sheet_util.py.
 * Both are tested with sample_sheet_empty_cells_spec.yml.
 */
export function acceptsEmptyText({ type, restrictions, validators }: SampleSheetColumnDefinition): boolean {
    return (
        type === "string" &&
        (!restrictions || restrictions.includes("")) &&
        (validators ?? []).every(validatorAcceptsEmptyText)
    );
}

/** What an empty cell of an optional column holds: no value, unless the column accepts empty text. */
export function emptyOptionalValue(columnDefinition: SampleSheetColumnDefinition): "" | null {
    return acceptsEmptyText(columnDefinition) ? "" : null;
}

function validatorAcceptsEmptyText(validator: Validator): boolean {
    switch (validator.type) {
        case "length": {
            const inRange = (validator.min ?? 0) <= 0 && (validator.max ?? 0) >= 0;
            return inRange !== Boolean(validator.negate);
        }
        case "regex": {
            const matches = matchesEmptyText(validator.expression);
            return matches !== undefined && matches !== Boolean(validator.negate);
        }
        case "in_range":
            // The server only checks this for numbers.
            return true;
    }
}

/**
 * Whether a validator's expression matches empty text, or `undefined` if it can't be told here. The server
 * takes expressions of Python, and those that mean something else in JavaScript are errors with the flag `u`.
 */
function matchesEmptyText(expression: string): boolean | undefined {
    try {
        return new RegExp(expression, "u").test("");
    } catch {
        return undefined;
    }
}
