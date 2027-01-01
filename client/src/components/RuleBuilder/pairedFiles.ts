import type { RowGroup } from "./rowGroups";

type Indicator = "forward" | "reverse" | "unpaired";
export type PairType = "paired" | "paired_or_unpaired";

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
