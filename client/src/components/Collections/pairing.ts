import type { GenericPair } from "@/components/Collections/common/buildCollectionModal";

export const COMMON_FILTERS = {
    illumina: ["_1", "_2"] as [string, string],
    Rs: ["_R1", "_R2"] as [string, string],
    Fs: ["_F", "_R"] as [string, string],
    dot12s: [".1.fastq", ".2.fastq"] as [string, string],
};
export type CommonFiltersType = keyof typeof COMMON_FILTERS;
export const DEFAULT_FILTER: CommonFiltersType = "illumina";

export interface HasName {
    name: string | null;
}

const MATCH_NOTHING = /(?!)/;

export function isValidFilter(filter: string): boolean {
    try {
        new RegExp(filter);
        return true;
    } catch {
        return false;
    }
}

/** Filters are typed by users, so a half-typed pattern such as `_1 (` must match nothing instead of throwing. */
function filterRegExp(filter: string): RegExp {
    return isValidFilter(filter) ? new RegExp(filter) : MATCH_NOTHING;
}

export function guessInitialFilterType(elements: HasName[]): CommonFiltersType | null {
    let illumina = 0;
    let dot12s = 0;
    let Rs = 0;
    let Fs = 0;

    //should we limit the forEach? What if there are 1000s of elements?
    elements.forEach((element) => {
        if (element.name?.includes(".1.fastq") || element.name?.includes(".2.fastq")) {
            dot12s++;
        } else if (element.name?.includes("_R1") || element.name?.includes("_R2")) {
            Rs++;
        } else if (element.name?.includes("_F") || element.name?.includes("_R")) {
            Fs++;
        } else if (element.name?.includes("_1") || element.name?.includes("_2")) {
            illumina++;
        }
    });
    // if we cannot filter don't set an initial filter and hide all the data
    if (illumina === 0 && dot12s === 0 && Rs === 0 && Fs === 0) {
        return null;
    } else if (illumina > dot12s && illumina > Rs && illumina > Fs) {
        return "illumina";
    } else if (dot12s > illumina && dot12s > Rs && dot12s > Fs) {
        return "dot12s";
    } else if (Rs > illumina && Rs > dot12s && Rs > Fs) {
        return "Rs";
    } else if (Fs > illumina && Fs > dot12s && Fs > Rs) {
        return "Fs";
    } else {
        return "illumina";
    }
}

function _defaultName(fwd: HasName, rev: HasName): string {
    return fwd.name + "_and_" + rev.name;
}

export function _guessNameForPair(
    fwd: HasName,
    rev: HasName,
    forwardFilter: RegExp,
    reverseFilter: RegExp,
    willRemoveExtensions: boolean,
) {
    const fwdName = fwd.name;
    const revName = rev.name;
    const fwdNameFilter = fwdName?.replace(forwardFilter, "");
    const revNameFilter = revName?.replace(reverseFilter, "");
    if (!fwdNameFilter || !revNameFilter || !fwdName || !revName) {
        return _defaultName(fwd, rev);
    }
    let lcs = naiveStartingAndEndingLCS(fwdNameFilter, revNameFilter);
    // remove url prefix if files were uploaded by url
    const lastSlashIndex = lcs.lastIndexOf("/");
    if (lastSlashIndex > 0) {
        const urlprefix = lcs.slice(0, lastSlashIndex + 1);
        lcs = lcs.replace(urlprefix, "");
    }

    if (willRemoveExtensions) {
        const lastDotIndex = lcs.lastIndexOf(".");
        if (lastDotIndex > 0) {
            let extension = lcs.slice(lastDotIndex, lcs.length);
            if ([".gz", ".bz", ".bzip", ".bz2"].indexOf(extension) !== -1) {
                const secondLastDotIndex = lcs.lastIndexOf(".", lastDotIndex - 1);
                if (secondLastDotIndex > 0) {
                    extension = lcs.slice(secondLastDotIndex, lcs.length);
                }
            }
            lcs = lcs.replace(extension, "");
        }
    }
    if (lcs.endsWith(".") || lcs.endsWith("_")) {
        lcs = lcs.substring(0, lcs.length - 1);
    }
    return lcs || _defaultName(fwd, rev);
}

export function guessNameForPair(
    fwd: HasName,
    rev: HasName,
    forwardFilter: string,
    reverseFilter: string,
    willRemoveExtensions: boolean,
) {
    return _guessNameForPair(
        fwd,
        rev,
        filterRegExp(forwardFilter || ""),
        filterRegExp(reverseFilter || ""),
        willRemoveExtensions,
    );
}

/** Return the concat'd longest common prefix and suffix from two strings */
export function naiveStartingAndEndingLCS(s1: string, s2: string) {
    let fwdLCS = "";
    let revLCS = "";
    let i = 0;
    let j: number;
    while (i < s1.length && i < s2.length) {
        if (s1[i] !== s2[i]) {
            break;
        }
        fwdLCS += s1[i];
        i += 1;
    }
    if (i === s1.length) {
        return s1;
    }
    if (i === s2.length) {
        return s2;
    }

    i = s1.length - 1;
    j = s2.length - 1;
    while (i >= 0 && j >= 0) {
        if (s1[i] !== s2[j]) {
            break;
        }
        revLCS = [s1[i], revLCS].join("");
        i -= 1;
        j -= 1;
    }
    return fwdLCS + revLCS;
}

export function createPair<T extends HasName>(fwd: T, rev: T, name: string): { forward: T; reverse: T; name: string } {
    // Ensure existence and don't pair something with itself
    if (!(fwd && rev) || fwd === rev) {
        throw new Error(`Bad pairing: ${[JSON.stringify(fwd), JSON.stringify(rev)]}`);
    }
    return { forward: fwd, reverse: rev, name: name };
}

/* This abstraction describes scoring function to attempt to auto match pairs with. */
export type MatchingFunction = (params: {
    matchTo: string;
    possible: string;
    index: number;
    bestMatch: { score: number; index: number };
}) => { score: number; index: number };

export const matchOnlyIfExact: MatchingFunction = (params) => {
    params = params || {};
    if (params.matchTo === params.possible) {
        return {
            index: params.index,
            score: 1.0,
        };
    }
    return params.bestMatch;
};

export const matchOnPercentOfStartingAndEndingLCS: MatchingFunction = (params) => {
    params = params || {};
    const match = naiveStartingAndEndingLCS(params.matchTo, params.possible).length;
    const score = match / Math.max(params.matchTo.length, params.possible.length);
    if (score > params.bestMatch.score) {
        return {
            index: params.index,
            score: score,
        };
    }
    return params.bestMatch;
};

// take in a matching function and return a function that will take two lists
// and yield all the pairs, the PairedListCollectionBuilder did stuff with state
// deep in body of the function. This version just modifies the given lists and
// returns pairs
export function statelessAutoPairFnBuilder<T extends HasName>(
    match: MatchingFunction,
    scoreThreshold: number,
    forwardFilter: string,
    reverseFilter: string,
    willRemoveExtensions: boolean,
) {
    function splicePairOutOfSuppliedLists(params: {
        listA: T[];
        indexA: number;
        listB: T[];
        indexB: number;
    }): { forward: T; reverse: T; name: string } | undefined {
        const a = params.listA.splice(params.indexA, 1)[0] as T;
        const b = params.listB.splice(params.indexB, 1)[0] as T;
        if (!a || !b) {
            return undefined;
        }
        const aInBIndex = params.listB.indexOf(a);
        const bInAIndex = params.listA.indexOf(b);
        if (aInBIndex !== -1) {
            params.listB.splice(aInBIndex, 1);
        }
        if (bInAIndex !== -1) {
            params.listA.splice(bInAIndex, 1);
        }
        const pairName = guessNameForPair(a, b, forwardFilter, reverseFilter, willRemoveExtensions);
        return createPair(a, b, pairName);
    }

    // compile these here outside of the loop
    const forwardRegExp = filterRegExp(forwardFilter);
    const reverseRegExp = filterRegExp(reverseFilter);

    function _preprocessMatch(params: {
        matchTo: T;
        possible: T;
        index: number;
        bestMatch: { score: number; index: number };
    }) {
        return Object.assign(params, {
            matchTo: params.matchTo.name?.replace(forwardRegExp || "", ""),
            possible: params.possible.name?.replace(reverseRegExp || "", ""),
            index: params.index,
            bestMatch: params.bestMatch,
        });
    }

    return function _strategy(params: { listA: T[]; listB: T[] }) {
        params = params || {};
        const listA = params.listA;
        const listB = params.listB;
        let indexA = 0;
        let indexB;

        let bestMatch = {
            score: 0.0,
            index: -1,
        };

        const paired = [];
        while (indexA < listA.length) {
            const matchTo = listA[indexA];
            bestMatch.score = 0.0;

            if (!matchTo) {
                continue;
            }
            for (indexB = 0; indexB < listB.length; indexB++) {
                const possible = listB[indexB] as T;
                if (listA[indexA] !== listB[indexB]) {
                    bestMatch = match(
                        _preprocessMatch({
                            matchTo: matchTo,
                            possible: possible,
                            index: indexB,
                            bestMatch: bestMatch,
                        }),
                    );
                    if (bestMatch.score === 1.0) {
                        break;
                    }
                }
            }
            if (bestMatch.score >= scoreThreshold) {
                const createdPair = splicePairOutOfSuppliedLists({
                    listA: listA,
                    indexA: indexA,
                    listB: listB,
                    indexB: bestMatch.index,
                });
                if (createdPair) {
                    paired.push(createdPair);
                }
            } else {
                indexA += 1;
            }
            if (!listA.length || !listB.length) {
                return paired;
            }
        }
        return paired;
    };
}

export function splitElementsByFilter<T extends HasName>(elements: T[], forwardFilter: string, reverseFilter: string) {
    const filters = [filterRegExp(forwardFilter), filterRegExp(reverseFilter)];
    const split: [T[], T[]] = [[], []];
    elements.forEach((e) => {
        filters.forEach((filter, i) => {
            if (e.name && filter.test(e.name)) {
                split[i]?.push(e);
            }
        });
    });
    return split;
}

export function autoDetectPairs<T extends HasName>(
    listA: T[],
    listB: T[],
    forwardFilter: string,
    reverseFilter: string,
    willRemoveExtensions: boolean,
) {
    function autoPairSimple(params: { listA: T[]; listB: T[] }) {
        return statelessAutoPairFnBuilder<T>(
            matchOnlyIfExact, // will only issue 1.0 scores if exact
            0.6,
            forwardFilter,
            reverseFilter,
            willRemoveExtensions,
        )(params);
    }

    function autoPairLCS(params: { listA: T[]; listB: T[] }) {
        return statelessAutoPairFnBuilder<T>(
            matchOnPercentOfStartingAndEndingLCS,
            0.99,
            forwardFilter,
            reverseFilter,
            willRemoveExtensions,
        )(params);
    }

    const listACopy = listA.slice();
    const listBCopy = listB.slice();

    let paired: GenericPair<T>[] = [];
    const simplePaired = autoPairSimple({
        listA: listACopy,
        listB: listBCopy,
    });
    paired = simplePaired ? simplePaired : paired;
    for (const pair of paired) {
        const indexA = listACopy.indexOf(pair.forward);
        if (indexA !== -1) {
            listACopy.splice(indexA, 1);
        }
        const indexB = listBCopy.indexOf(pair.reverse);
        if (indexB !== -1) {
            listBCopy.splice(indexB, 1);
        }
    }

    const pairedStrategy = autoPairLCS({
        listA: listACopy,
        listB: listBCopy,
    });
    paired = pairedStrategy ? paired.concat(pairedStrategy) : paired;
    return paired;
}

export type AutoPairingResult<T extends HasName> = {
    pairs: GenericPair<T>[];
    unpaired: T[];
    forwardFilter: string;
    reverseFilter: string;
};

export function splitIntoPairedAndUnpaired<T extends HasName>(
    elements: T[],
    forwardFilter: string,
    reverseFilter: string,
    willRemoveExtensions: boolean,
): AutoPairingResult<T> {
    if (forwardFilter === "" || reverseFilter === "") {
        return { pairs: [], unpaired: elements.slice(), forwardFilter, reverseFilter };
    }
    const [forwardEls, reverseEls] = splitElementsByFilter(elements, forwardFilter, reverseFilter);
    const pairs = autoDetectPairs(forwardEls, reverseEls, forwardFilter, reverseFilter, willRemoveExtensions);
    const unpaired = elements.slice();
    for (const pair of pairs) {
        const indexF = unpaired.indexOf(pair.forward);
        if (indexF !== -1) {
            unpaired.splice(indexF, 1);
        }
        const indexR = unpaired.indexOf(pair.reverse);
        if (indexR !== -1) {
            unpaired.splice(indexR, 1);
        }
    }
    return { pairs: pairs, unpaired: unpaired, forwardFilter, reverseFilter };
}

export function autoPairWithCommonFilters<T extends HasName>(elements: T[], willRemoveExtensions: boolean) {
    const filterType = guessInitialFilterType(elements);
    if (filterType) {
        const [forwardFilter, reverseFilter] = COMMON_FILTERS[filterType];
        const { pairs, unpaired } = splitIntoPairedAndUnpaired(
            elements,
            forwardFilter,
            reverseFilter,
            willRemoveExtensions,
        );
        return { filterType, forwardFilter, reverseFilter, pairs, unpaired };
    } else {
        return { filterType, forwardFilter: undefined, reverseFilter: undefined, pairs: [], unpaired: elements };
    }
}

const WORD_END = "(?![A-Za-z0-9])";

/** One of the marks of `COMMON_FILTERS` at the end of a word, so not the `_R` of `_Rep1` or the `_1` of `_12`. */
const READ_MARK = new RegExp(
    `(${Object.values(COMMON_FILTERS)
        .flat()
        .map((mark) => mark.replaceAll(".", "\\."))
        .join("|")})${WORD_END}`,
);

/** Trim Galore adds this to the mark that a name has already, as in `a_R1_val_1`. */
const TRIMMED_MARK = new RegExp(`_val_[12]${WORD_END}`);

/** Other ways to name the reads, which explain why the text of two names differs. */
const OTHER_READ_LABEL = new RegExp(`(^|[^A-Za-z0-9])(fwd|rev|forward|reverse|r[12]|read[12])${WORD_END}`, "i");

const REVERSE_MARKS = new Map<string, string>(Object.values(COMMON_FILTERS));

/** Splits a name into text and marks that take turns: `a_R1.fastq` becomes `a`, `_R1` and `.fastq`. */
function splitAtMarks(name: string | null): string[] {
    return (name ?? "").replace(TRIMMED_MARK, "").split(READ_MARK);
}

/** Whether a split name has a mark, and no other label in its text that could be the read instead. */
function hasKnownRead(parts: string[]): boolean {
    return parts.length > 1 && !parts.some((part, index) => index % 2 === 0 && OTHER_READ_LABEL.test(part));
}

/** Whether two split names only differ in one mark, which is the first of its kind in `forward` and the second in `reverse`. */
function differInRead(forward: string[], reverse: string[]): boolean {
    const differing = forward.flatMap((part, index) => (part === reverse[index] ? [] : [index]));
    const [index] = differing;
    if (forward.length !== reverse.length || index === undefined || differing.length > 1) {
        return false;
    }
    const mark = forward[index]!;
    // A number before another mark is a replicate: `a_1_R1` and `a_2_R1` are both forward reads
    const isReplicate = COMMON_FILTERS.illumina.includes(mark) && index !== forward.length - 2;
    return !isReplicate && REVERSE_MARKS.get(mark) === reverse[index];
}

export type PairProblem = "swapped" | "mismatched";

/**
 * Checks whether the names of two files speak against making them a pair.
 *
 * @returns Nothing if the names fit, or if they don't say which reads the files contain. That is the case without a
 * mark in both names, with another label for the reads, or if the names still differ after the last mark, as in
 * `patient_1_tumor` and `patient_1_normal`
 */
export function findPairProblem(forward: HasName, reverse: HasName): PairProblem | undefined {
    const forwardParts = splitAtMarks(forward.name);
    const reverseParts = splitAtMarks(reverse.name);
    if (differInRead(forwardParts, reverseParts)) {
        return undefined;
    }
    if (differInRead(reverseParts, forwardParts)) {
        return "swapped";
    }
    const haveKnownReads = hasKnownRead(forwardParts) && hasKnownRead(reverseParts);
    return haveKnownReads && forwardParts.at(-1) === reverseParts.at(-1) ? "mismatched" : undefined;
}
