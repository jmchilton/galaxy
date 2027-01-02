import type { SampleSheetColumnDefinition } from "@/api";

type Validator = NonNullable<SampleSheetColumnDefinition["validators"]>[number];

/**
 * Whether empty text is a valid value of a column, as it is in most columns for text.
 *
 * It is also false if the client can't tell, which is safe for optional columns, as they can have no value instead.
 * A cell of a required column must not be refused because of it.
 *
 * Keep in step with `accepts_empty_text` in lib/galaxy/model/dataset_collections/types/sample_sheet_util.py.
 * Both are tested with sample_sheet_empty_cells_spec.yml.
 */
function acceptsEmptyText({ type, restrictions, validators }: SampleSheetColumnDefinition): boolean {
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
 * Whether a validator's expression matches empty text, or `undefined` if that can't be told here.
 *
 * The server takes expressions of Python. Most of what JavaScript reads in another way is an error with the flag
 * `u`. So are escapes that JavaScript doesn't need, such as `\_`, which are written as code points to avoid that.
 * A reference to a group that took no part in the match is no error, but only matches in JavaScript.
 */
function matchesEmptyText(expression: string): boolean | undefined {
    const readable = expression.replace(/\\([^A-Za-z0-9])/gu, (_match, character: string) => {
        return `\\u{${character.codePointAt(0)!.toString(16)}}`;
    });
    if (/\\[1-9k]/.test(readable)) {
        return undefined;
    }
    try {
        return new RegExp(readable, "u").test("");
    } catch {
        return undefined;
    }
}
