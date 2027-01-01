import { readIndicators } from "./pairedFiles";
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

/**
 * Describe the samples whose files are neither a pair nor one unpaired file.
 *
 * Samples with an unknown indicator are left out, and a repeated one isn't pointed out. Both are errors
 * of their own when the collection is built.
 */
export function describePairProblems(samples: RowGroup[]): string[] {
    const withoutForward: string[][] = [];
    const pairedAndUnpaired: string[][] = [];
    for (const { path, files } of samples) {
        const indicators = new Set(readIndicators(files, "paired_or_unpaired"));
        if (indicators.has(undefined)) {
            continue;
        }
        if (indicators.has("unpaired") && indicators.size > 1) {
            pairedAndUnpaired.push(path);
        } else if (indicators.has("reverse") && !indicators.has("forward")) {
            withoutForward.push(path);
        }
    }

    return [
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
