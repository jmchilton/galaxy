import { allowedIndicators, type PairType, readIndicators } from "./pairedFiles";
import type { RowGroup } from "./rowGroups";

const MAX_PLACES_NAMED = 5;

function namePlace(path: string[]): string {
    if (path.length === 0) {
        return "the collection (no list identifier is chosen)";
    }
    return path.map((identifier) => identifier.trim() || "(empty)").join(" / ");
}

/** Describe a problem once for all places that have it, but don't name them all if there are many. */
function describeProblem(places: string[][], describe: (names: string) => string): string[] {
    if (places.length === 0) {
        return [];
    }
    const names = places.slice(0, MAX_PLACES_NAMED).map(namePlace).join(", ");
    const unnamedCount = places.length - MAX_PLACES_NAMED;
    return [describe(unnamedCount > 0 ? `${names} and ${unnamedCount} more` : names)];
}

/** Describe the samples whose files aren't what the type of pair asks for. Each has only its first problem. */
function describePairProblems(samples: RowGroup[], pairType: PairType): string[] {
    const unknown: string[][] = [];
    const repeated: string[][] = [];
    const withoutForward: string[][] = [];
    const pairedAndUnpaired: string[][] = [];
    const isOptional = pairType === "paired_or_unpaired";
    for (const { path, files } of samples) {
        const indicators = readIndicators(files, pairType);
        if (indicators.includes(undefined)) {
            unknown.push([...path, `"${files[indicators.indexOf(undefined)]!.identifier}"`]);
        } else if (new Set(indicators).size < indicators.length) {
            repeated.push(path);
        } else if (indicators.includes("unpaired") && indicators.length > 1) {
            pairedAndUnpaired.push(path);
        } else if (isOptional && indicators.includes("reverse") && !indicators.includes("forward")) {
            withoutForward.push(path);
        }
    }

    return [
        ...describeProblem(
            unknown,
            (names) =>
                `There is an unknown pair indicator: ${names}. Use one of ${allowedIndicators(pairType).join(", ")}.`,
        ),
        ...describeProblem(
            repeated,
            (names) =>
                `There is more than one file with the same pair indicator for ${names}. If these are different samples, choose another column as list identifier. Otherwise filter out the extra rows or correct your data.`,
        ),
        ...describeProblem(
            withoutForward,
            (names) =>
                `There is a reverse file but no forward file for ${names}. Filter out the row, or correct your data: add the forward file, or use the indicator "unpaired" if the file has no partner.`,
        ),
        ...describeProblem(
            pairedAndUnpaired,
            (names) =>
                `There is an unpaired file next to a forward or reverse file for ${names}. Filter out the extra rows or correct your data. A sample can have either one unpaired file or a pair.`,
        ),
    ];
}

/** Describe the identifiers that more than one file of the same list has. */
function describeListProblems(lists: RowGroup[]): string[] {
    const repeated = lists.flatMap(({ path, files }) => {
        const seen = new Set<string>();
        const repeats = new Set<string>();
        for (const { identifier } of files) {
            (seen.has(identifier) ? repeats : seen).add(identifier);
        }
        return [...repeats].map((identifier) => [...path, identifier]);
    });
    return describeProblem(
        repeated,
        (names) =>
            `There is more than one file with the identifier ${names}. Choose another column as list identifier, or, if these files are pairs, a column as paired-end indicator. Otherwise filter out the extra rows or correct your data.`,
    );
}

/** Describe what keeps the files from getting their places in lists, or in pairs if there is a type of pair. */
export function describeIdentifierProblems(groups: RowGroup[], pairType?: PairType): string[] {
    return pairType ? describePairProblems(groups, pairType) : describeListProblems(groups);
}
