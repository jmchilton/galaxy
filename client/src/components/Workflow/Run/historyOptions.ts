import { differenceBy } from "lodash";

import { type HistoryItemSummary, isHDCA } from "@/api";
import {
    type DataOption,
    DEFAULT_OPTIONS_PAGE_SIZE,
    type OptionsMetaEntry,
    sameItemKey,
} from "@/components/Form/Elements/FormData/types";

import { searchHistoryContents } from "./services";

/** A data input as the server describes it, with the options it offers by source */
export interface DataInput {
    type?: string;
    tag?: string;
    options?: Record<string, DataOption[]>;
    options_meta?: Record<string, OptionsMetaEntry>;
    acceptable_extensions?: string[];
}

interface PageRequest {
    offset?: number;
    limit?: number;
    search?: string;
}

/** Loads the next page of history items, or a page of search results, into the options of a workflow input. */
export async function loadHistoryOptions(historyId: string, input: DataInput, src: string, request: PageRequest) {
    const { offset = 0, limit = DEFAULT_OPTIONS_PAGE_SIZE, search } = request;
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
    const present = input.options?.[src] ?? [];
    input.options = {
        ...input.options,
        [src]: [...present, ...differenceBy(items.map(toOption), present, sameItemKey)],
    };
    input.options_meta = { ...input.options_meta, [src]: { offset, limit, has_more: items.length === limit } };
}

function toOption(item: HistoryItemSummary): DataOption {
    return {
        id: item.id,
        src: isHDCA(item) ? "hdca" : "hda",
        hid: item.hid,
        name: item.name ?? "",
        batch: false,
        keep: false,
        tags: item.tags,
    };
}
