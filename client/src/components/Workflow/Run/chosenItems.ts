import { mapValues, uniqBy } from "lodash";

import { type HistoryItemSummary, isHDCA } from "@/api";
import { VALID_INPUT_DATASET_STATES } from "@/api/datasets";
import { matchCollectionType } from "@/components/Form/Elements/FormData/collectionMatch";
import {
    type DataOption,
    type DataValue,
    itemUniqueKey,
    type OptionsMetaEntry,
    sameItemKey,
} from "@/components/Form/Elements/FormData/types";

import { getHistoryItems } from "./services";

/** A data input as the server describes it, with the options it offers by source */
export interface DataInput {
    type?: string;
    tag?: string;
    options?: Record<string, DataOption[]>;
    pinned?: Record<string, DataOption[]>;
    missing?: DataOption[];
    options_meta?: Record<string, OptionsMetaEntry>;
    acceptable_extensions?: string[];
    collection_types?: string[] | null;
}

/** A data input and the value it has in the form */
export interface ChosenItems {
    input: DataInput;
    value?: DataValue | null;
}

/** Sources that can be looked up in the history */
const HISTORY_SOURCES = ["hda", "hdca"];

/** Sources that stay usable in any history */
const UNCHECKED_SOURCES = ["dce", "ldda"];

/** States in which the extension of a dataset is final */
const FINISHED_STATES = ["ok", "empty", "deferred"];

const DOES_NOT_FIT = "doesn't fit this input";

/**
 * Adds the chosen items that an input doesn't offer to its `pinned` options, so that new options never cost the
 * user's choice. Inputs offer only their first page of options, and no deleted, hidden or failed items.
 * Chosen items that aren't in the history are listed as `missing`. Nothing else in the options names a chosen item.
 *
 * Call it before the form gets the new options.
 *
 * @param getChosenItems - the new inputs with their present values. Values can change during the lookup.
 * @returns whether the lookup worked. If it didn't, items can be listed as missing that are in the history.
 */
export async function pinChosenItems(historyId: string, getChosenItems: () => ChosenItems[]) {
    const items = new Map<string, HistoryItemSummary | undefined>();
    let complete = true;
    const findUnknown = () =>
        getChosenItems()
            .flatMap(findUnlistedValues)
            .filter((value) => HISTORY_SOURCES.includes(value.src) && !items.has(sameItemKey(value)));

    for (let unknown = findUnknown(); unknown.length > 0; unknown = findUnknown()) {
        unknown.forEach((value) => items.set(sameItemKey(value), undefined));
        try {
            const found: HistoryItemSummary[] = await getHistoryItems(historyId, unknown);
            found.forEach((item) => items.set(sameItemKey({ id: item.id, src: isHDCA(item) ? "hdca" : "hda" }), item));
        } catch (e) {
            console.warn("looking up the chosen inputs failed", e);
            complete = false;
        }
    }

    for (const chosen of getChosenItems()) {
        const { input } = chosen;
        const unlisted = findUnlistedValues(chosen);
        const unlistedKeys = new Set(unlisted.map(sameItemKey));
        const offeredKeys = new Set(Object.values(input.options ?? {}).flatMap((options) => options.map(sameItemKey)));
        const pinned = { ...input.pinned };
        input.missing = [];
        for (const value of unlisted) {
            const item = items.get(sameItemKey(value));
            if (item || UNCHECKED_SOURCES.includes(value.src)) {
                const option = item
                    ? toPinnedOption(input, value, item, offeredKeys.has(sameItemKey(value)))
                    : toUncheckedOption(input, value);
                pinned[value.src] = [...(pinned[value.src] ?? []), option];
            } else {
                const what = value.src === "hdca" ? "collection" : "dataset";
                const unavailable = `The chosen ${what} isn't in this history. Please choose again.`;
                input.missing.push({ ...value, unavailable });
            }
        }
        input.pinned = pinned;
        input.options = mapValues(input.options, (options) =>
            options.filter((option) => !unlistedKeys.has(sameItemKey(option))),
        );
    }
    return complete;
}

function findUnlistedValues({ input, value }: ChosenItems): DataOption[] {
    // The server keeps the unusable items of a tool step in its options and marks them with `keep`.
    const offered = Object.values(input.options ?? {})
        .flat()
        .filter((option) => !option.keep || UNCHECKED_SOURCES.includes(option.src));
    const listed = new Set([...offered, ...Object.values(input.pinned ?? {}).flat()].map(sameItemKey));
    const unlisted = (value?.values ?? []).filter((entry) => entry?.id && !listed.has(sameItemKey(entry)));
    return uniqBy(unlisted, itemUniqueKey);
}

/** @param isMarked - whether the server lists the item, but marks it as listed only because it was chosen */
function toPinnedOption(input: DataInput, value: DataOption, item: HistoryItemSummary, isMarked: boolean): DataOption {
    const option = toOption(input, item);
    // Apart from hidden items, those don't fit the input.
    const isRefused = item.visible && isMarked;
    return {
        ...option,
        map_over_type: value.map_over_type ?? option.map_over_type,
        unavailable: option.unavailable ?? (isRefused ? describeProblem(item, DOES_NOT_FIT) : undefined),
    };
}

/** A library dataset or an element of a collection. They don't depend on the history, so they aren't looked up. */
function toUncheckedOption(input: DataInput, value: DataOption): DataOption {
    const isLibraryDataset = value.src === "ldda";
    const takesCollection = input.type === "data_collection";
    return {
        ...value,
        name: isLibraryDataset ? "Library dataset" : "Collection element",
        is_dataset: !takesCollection,
        batch: false,
        keep: true,
        tags: [],
        unavailable:
            isLibraryDataset && takesCollection
                ? `A library dataset ${DOES_NOT_FIT}. Please choose another one.`
                : undefined,
    };
}

/** The option of an input for an item of the history, with a message if the input can't use it */
export function toOption(input: DataInput, item: HistoryItemSummary): DataOption {
    const match = matchInput(input, item);
    const problem = findProblem(item) ?? (match ? undefined : DOES_NOT_FIT);
    return {
        id: item.id,
        src: isHDCA(item) ? "hdca" : "hda",
        hid: item.hid,
        name: item.name ?? "",
        batch: false,
        keep: false,
        map_over_type: match?.mapOverType ?? undefined,
        tags: item.tags,
        unavailable: problem && describeProblem(item, problem),
    };
}

function describeProblem(item: HistoryItemSummary, problem: string) {
    return `${isHDCA(item) ? "Collection" : "Dataset"} ${item.hid} ${problem}. Please choose another one.`;
}

function getDatasetStates(item: HistoryItemSummary): string[] {
    return isHDCA(item) ? Object.keys(item.elements_states ?? {}) : [item.state];
}

/** Why an item can't be used as the input of any workflow */
function findProblem(item: HistoryItemSummary): string | undefined {
    if (item.deleted) {
        return "has been deleted";
    }
    if (!getDatasetStates(item).every((state) => VALID_INPUT_DATASET_STATES.includes(state))) {
        if (isHDCA(item)) {
            return "has datasets that failed";
        }
        return item.state === "discarded" ? "has been discarded" : "has failed";
    }
    if (isHDCA(item) && item.populated_state === "failed") {
        return "has failed";
    }
    return undefined;
}

/**
 * How an input takes an item, or null if it doesn't. A request can name an item that doesn't fit.
 * The column definitions of sample sheets aren't compared, as the summary of a collection doesn't have them.
 */
function matchInput(input: DataInput, item: HistoryItemSummary): { mapOverType: string | null } | null {
    if (isHDCA(item) !== (input.type === "data_collection") || !hasAcceptedExtensions(input, item)) {
        return null;
    }
    if (isHDCA(item) && input.collection_types?.length) {
        return matchCollectionType(item.collection_type, input.collection_types);
    }
    return { mapOverType: null };
}

function hasAcceptedExtensions(input: DataInput, item: HistoryItemSummary) {
    const accepted = input.acceptable_extensions ?? [];
    if (accepted.length === 0 || !getDatasetStates(item).every((state) => FINISHED_STATES.includes(state))) {
        return true;
    }
    const extensions = isHDCA(item) ? (item.elements_datatypes ?? []) : [item.extension ?? ""];
    return extensions.every((extension) => accepted.includes(extension));
}
