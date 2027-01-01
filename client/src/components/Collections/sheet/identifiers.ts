import { stripExtension } from "@/components/Collections/common/stripExtension";
import type { HasName } from "@/components/Collections/pairing";
import type { GenericPair } from "@/components/History/adapters/buildCollectionModal";

import type { AgRowData } from "./useSampleSheetGrid";

/** The file name in a link, without a query after it. Some links only have the file name in their query. */
export function fileNameFromUri(uri: string): string {
    const nameInPath = uri.split("?")[0]!.split("/").pop()!;
    const nameInQuery = uri.split("/").pop()!.split("?")[0]!;
    return [nameInPath, nameInQuery].find((name) => name.includes(".")) || nameInPath || nameInQuery || uri;
}

/** Links like `download?id=1` keep their query, as only that tells them apart. */
function identifierForUri(uri: string): string {
    const fileName = fileNameFromUri(uri);
    const name = fileName.includes(".") ? fileName : uri.split("/").pop() || uri;
    return stripExtension(name) || name;
}

function wordsWithSeparators(name: string): string[] {
    return name.match(/[._-]*[^._-]+/g) ?? [];
}

/**
 * The words that both names of a pair have in the same place: `s1_L001` for `s1_R1_L001.fq` and `s1_R2_L001.fq`.
 * `guessNameForPair` compares letters, and would make up `SRR00` for `SRR100.fq` and `SRR200.fq`.
 */
function identifierForPair(forwardUri: string, reverseUri: string): string {
    const forward = identifierForUri(forwardUri);
    const reverseWords = wordsWithSeparators(identifierForUri(reverseUri));
    const sharedWords = wordsWithSeparators(forward).filter((word, index) => word === reverseWords[index]);
    return sharedWords.join("").replace(/^[._-]+/, "") || forward;
}

interface SampleName {
    name: string;
    /** Whether the name came with the links. */
    isGiven?: boolean;
}

/**
 * Number the names that come up again: `quant`, `quant_2`. Numbered names that exist already are skipped.
 * Given names stay as they are, and no other sample gets them.
 */
function numberRepeatedNames(samples: SampleName[]): string[] {
    const existing = new Set(samples.map(({ name }) => name));
    const used = new Set(samples.filter(({ isGiven }) => isGiven).map(({ name }) => name));
    const counts = new Map<string, number>();
    return samples.map(({ name, isGiven }) => {
        if (isGiven) {
            return name;
        }
        let uniqueName = name;
        let count = counts.get(name) ?? 1;
        while (used.has(uniqueName) || (uniqueName !== name && existing.has(uniqueName))) {
            count += 1;
            uniqueName = `${name}_${count}`;
        }
        counts.set(name, count);
        used.add(uniqueName);
        return uniqueName;
    });
}

/** Name the rows of a table of links after their files, unless the column after the links has a name. */
export function withAutoListIdentifiers(rows: string[][], linksPerRow: 1 | 2): string[][] {
    const samples = rows.map((row) => {
        const [uri, pairedUri] = row;
        const given = row[linksPerRow] ?? "";
        if (given.trim() || !uri?.trim()) {
            return { name: given, isGiven: true };
        }
        if (linksPerRow === 2 && pairedUri?.trim()) {
            return { name: identifierForPair(uri, pairedUri) };
        }
        return { name: identifierForUri(uri) };
    });
    const identifiers = numberRepeatedNames(samples);
    return rows.map((row, index) => {
        const links = Array.from({ length: linksPerRow }, (_, column) => row[column] ?? "");
        return [...links, identifiers[index]!, ...row.slice(linksPerRow + 1)];
    });
}

type HasUri = HasName & { uri: string };

/** Rows for automatic pairs and the files that are left over, in the columns of a table of links. */
export function rowsForPairs(pairs: GenericPair<HasUri>[], unpaired: HasUri[]): string[][] {
    const samples = [
        ...pairs.map(({ forward, reverse, name }) => ({ links: [forward.uri, reverse.uri], name })),
        ...unpaired.map(({ uri }) => ({ links: [uri, ""], name: identifierForUri(uri) })),
    ];
    const identifiers = numberRepeatedNames(samples);
    return samples.map(({ links }, index) => [...links, identifiers[index]!]);
}

function enumerate(items: string[]): string {
    return items.length > 2 ? `${items[0]}, ${items[1]} and ${items.length - 2} more` : items.join(" and ");
}

/** What is wrong with the identifiers of a sheet. Galaxy would only store one of the samples that share one. */
export function identifierProblem(rows: AgRowData[]): string | undefined {
    const linksByIdentifier = new Map<string, string[]>();
    rows.forEach((row, index) => {
        const identifier = String(row["list_identifiers"] ?? "");
        const key = identifier.trim() ? identifier : "";
        const link = String(row["url"] || row["url_1"] || `row ${index + 1}`);
        linksByIdentifier.set(key, linksByIdentifier.get(key) ?? []);
        linksByIdentifier.get(key)!.push(link);
    });
    const unnamed = linksByIdentifier.get("");
    if (unnamed) {
        return `"Element identifier" is missing for ${enumerate(unnamed)}.`;
    }
    const [repeated, ...others] = [...linksByIdentifier].filter(([, links]) => links.length > 1);
    if (repeated) {
        const [identifier, links] = repeated;
        const alsoRepeated =
            others.length > 0 ? ` Also repeated: ${enumerate(others.map(([name]) => `"${name}"`))}.` : "";
        return `"Element identifier" must be unique, but "${identifier}" is used for ${enumerate(links)}.${alsoRepeated}`;
    }
    return undefined;
}
