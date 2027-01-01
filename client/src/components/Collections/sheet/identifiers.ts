import { stripExtension } from "@/components/Collections/common/stripExtension";
import type { HasName } from "@/components/Collections/pairing";
import type { GenericPair } from "@/components/History/adapters/buildCollectionModal";

/** The file name in a link, without a query after it. */
export function fileNameFromUri(uri: string): string {
    const parts = uri.split("/");
    const last_part = parts[parts.length - 1] ?? uri;
    if (last_part.indexOf("?") !== -1) {
        // remove the query string
        return last_part.split("?")[0] as string;
    } else {
        return last_part;
    }
}

export function withAutoListIdentifiers(rows: string[][]): string[][] {
    const seenBasenames = new Map<string, number>();
    return rows.map((row) => {
        if (row.length === 1 && row[0]) {
            const uri = row[0];
            let basename = uri.split("/").pop() || uri;

            if (seenBasenames.has(basename)) {
                const count = seenBasenames.get(basename)! + 1;
                seenBasenames.set(basename, count);
                basename = `${basename}_${count}`;
            } else {
                seenBasenames.set(basename, 1);
            }

            return [uri, stripExtension(basename)];
        }
        return row;
    });
}

type HasUri = HasName & { uri: string };

/** Rows for automatic pairs and the files that are left over, in the columns of a table of links. */
export function rowsForPairs(pairs: GenericPair<HasUri>[], unpaired: HasUri[]): string[][] {
    return [
        ...pairs.map(({ forward, reverse, name }) => [forward.uri, reverse.uri, name]),
        ...unpaired.map(({ uri }) => [uri, "", stripExtension(fileNameFromUri(uri))]),
    ];
}
