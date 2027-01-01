type Indicator = "forward" | "reverse" | "unpaired";
type PairType = "paired" | "paired_or_unpaired";

/** What a cell can say, in any case, about the place of a file in its pair. */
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

/** Read a cell that says what a file is in its pair. Undefined if it isn't a known indicator. */
export function parseIndicator(cell: string, pairType: PairType): Indicator | undefined {
    const text = cell.toLowerCase();
    return spellingsFor(pairType).find(([spelling]) => spelling.toLowerCase() === text)?.[1];
}
