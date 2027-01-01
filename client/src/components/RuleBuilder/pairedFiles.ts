import type { RowGroup } from "./rowGroups";

type Indicator = "forward" | "reverse" | "unpaired";
type PairType = "paired" | "paired_or_unpaired";

/** What a cell can say, in upper or lower case, about the place of a file in its pair. */
const SPELLINGS: [string, Indicator][] = [
    ["F", "forward"],
    ["R", "reverse"],
    ["1", "forward"],
    ["2", "reverse"],
    ["R1", "forward"],
    ["R2", "reverse"],
    ["forward", "forward"],
    ["reverse", "reverse"],
    ["unpaired", "unpaired"],
    ["u", "unpaired"],
];

function spellingsFor(pairType: PairType) {
    return SPELLINGS.filter(([, indicator]) => pairType === "paired_or_unpaired" || indicator !== "unpaired");
}

/** What can be written in the indicator column, for messages. */
export function allowedIndicators(pairType: PairType): string[] {
    return spellingsFor(pairType).map(([spelling]) => spelling);
}

function parseIndicator(cell: string, pairType: PairType): Indicator | undefined {
    const text = cell.toLowerCase();
    return spellingsFor(pairType).find(([spelling]) => spelling.toLowerCase() === text)?.[1];
}

/**
 * Read what each file of a sample is. Undefined for a file whose indicator isn't known.
 * In an optional pair, a forward file without a partner is unpaired.
 */
export function readIndicators(files: RowGroup["files"], pairType: PairType): (Indicator | undefined)[] {
    const indicators = files.map(({ identifier }) => parseIndicator(identifier, pairType));
    const isLoneForward = indicators.length === 1 && indicators[0] === "forward";
    return isLoneForward && pairType === "paired_or_unpaired" ? ["unpaired"] : indicators;
}

const MAX_SAMPLES_NAMED = 5;

function nameSample({ path }: RowGroup): string {
    if (path.length === 0) {
        return "the collection (no list identifier is chosen)";
    }
    return path.map((identifier) => identifier.trim() || "(empty)").join(" / ");
}

function nameSamples(samples: RowGroup[]): string {
    const names = samples.slice(0, MAX_SAMPLES_NAMED).map(nameSample).join(", ");
    const unnamedCount = samples.length - MAX_SAMPLES_NAMED;
    return unnamedCount > 0 ? `${names} and ${unnamedCount} more` : names;
}

/**
 * Describe the samples whose files are neither a pair nor one unpaired file.
 *
 * Samples with an unknown indicator are left out, and a repeated one isn't pointed out. Both are errors
 * of their own when the collection is built.
 */
export function describeMismatches(samples: RowGroup[]): string[] {
    const withoutForward: RowGroup[] = [];
    const pairedAndUnpaired: RowGroup[] = [];
    for (const sample of samples) {
        const indicators = new Set(readIndicators(sample.files, "paired_or_unpaired"));
        if (indicators.has(undefined)) {
            continue;
        }
        if (indicators.has("unpaired") && indicators.size > 1) {
            pairedAndUnpaired.push(sample);
        } else if (indicators.has("reverse") && !indicators.has("forward")) {
            withoutForward.push(sample);
        }
    }

    const messages: string[] = [];
    if (withoutForward.length > 0) {
        messages.push(
            `There is a reverse file but no forward file for ${nameSamples(withoutForward)}. Filter out the row, or correct your data: add the forward file, or use the indicator "unpaired" if the file has no partner.`,
        );
    }
    if (pairedAndUnpaired.length > 0) {
        messages.push(
            `There is an unpaired file next to a forward or reverse file for ${nameSamples(pairedAndUnpaired)}. Filter out the extra rows or correct your data. A sample can have either one unpaired file or a pair.`,
        );
    }
    return messages;
}
