import { differenceBy } from "lodash";

import type { HistoryItemSummary } from "@/api";
import { type DataOption, DEFAULT_OPTIONS_PAGE_SIZE, sameItemKey } from "@/components/Form/Elements/FormData/types";

import { type DataInput, toOption } from "./chosenItems";
import { searchHistoryContents } from "./services";

/** How many pages are read at most to fill one page of options */
const MAX_PAGES = 10;

interface PageRequest {
    offset?: number;
    limit?: number;
    search?: string;
}

/** The request that an input made last */
const latestRequests = new WeakMap<DataInput, PageRequest>();

/**
 * Loads the next page of history items, or a page of search results, into the options of a workflow input.
 *
 * The history can't be filtered by what makes a collection fit. So this goes on reading until half a page fits, as the
 * list doesn't ask for more while its end stays in view.
 */
export async function loadHistoryOptions(historyId: string, input: DataInput, src: string, request: PageRequest) {
    const { limit = DEFAULT_OPTIONS_PAGE_SIZE, search } = request;
    let offset = request.offset ?? 0;
    const fitting: DataOption[] = [];
    let hasMore = true;
    latestRequests.set(input, request);
    for (let page = 1; ; page++) {
        const items: HistoryItemSummary[] = await searchHistoryContents(historyId, {
            extensions: input.acceptable_extensions ?? [],
            type: src === "hdca" ? "dataset_collection" : "dataset",
            tag: input.tag,
            // ``data_collection`` parameters offer hidden collections too.
            visibleOnly: input.type !== "data_collection",
            search,
            offset,
            limit,
        });
        if (latestRequests.get(input) !== request) {
            // A newer search replaces this one, and scrolling has to go on in the newer one.
            return;
        }
        fitting.push(...items.map((item) => toOption(input, item)).filter((option) => !option.unavailable));
        hasMore = items.length === limit;
        if (!hasMore || fitting.length >= limit / 2 || page === MAX_PAGES) {
            break;
        }
        offset += limit;
    }
    const present = input.options?.[src] ?? [];
    input.options = { ...input.options, [src]: [...present, ...differenceBy(fitting, present, sameItemKey)] };
    input.options_meta = { ...input.options_meta, [src]: { offset, limit, has_more: hasMore } };
}
