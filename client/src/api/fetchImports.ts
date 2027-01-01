import { GalaxyApi, type HDADetailed, type HDASummary, type HDCASummary } from "@/api";
import type { AnyFetchTarget, FetchDataPayload, FetchDataResponse } from "@/api/tools";
import STATES from "@/utils/datasetStates";
import { rethrowSimpleWithStatus } from "@/utils/simple-error";

/** A dataset or collection that a finished fetch job created but couldn't fill with data. */
export interface FailedImport {
    hid: number;
    name: string;
    reason: string;
}

/** What a finished fetch job didn't import. */
export interface ImportFailures {
    failures: FailedImport[];
    /** Whether the same job imported other items too. Only looked up if there are failures. */
    partial: boolean;
}

/** What is known about the datasets, or the collections, of a fetch job. */
interface CheckedItems {
    failures: FailedImport[];
    /** Whether some are known to be imported. */
    someImported: boolean;
}

/** The name Galaxy gives to a collection whose request has no `name`. It has none if that is null or empty. */
const UNNAMED_COLLECTION = "unnamed collection";

const PAGE_SIZE = 50;

/** A filter of the history contents API, e.g. `["state-eq", "error"]`. */
type Filter = [name: string, value: string];

/** The part of a history that can have items of a fetch job. All of it can be large. */
interface HistoryPart {
    historyId: string;
    sinceFilter: Filter;
}

/** The history items by their `history_content_type`. */
interface HistoryItems {
    /** Galaxy only returns the picked properties if they are in `keys`. */
    dataset: HDASummary & Partial<Pick<HDADetailed, "creating_job" | "misc_info">>;
    dataset_collection: HDCASummary;
}

interface ItemOptions {
    filters?: Filter[];
    keys?: string;
    limit?: number;
    offset?: number;
}

async function fetchItems<T extends keyof HistoryItems>(
    { historyId, sinceFilter }: HistoryPart,
    type: T,
    { filters = [], ...options }: ItemOptions = {},
) {
    const allFilters: Filter[] = [["history_content_type-eq", type], sinceFilter, ...filters];
    const { data, error, response } = await GalaxyApi().GET("/api/histories/{history_id}/contents", {
        params: {
            path: { history_id: historyId },
            query: {
                v: "dev",
                view: "summary",
                q: allFilters.map(([name]) => name),
                qv: allFilters.map(([, value]) => value),
                order: "hid-asc",
                ...options,
            },
        },
    });
    if (error) {
        rethrowSimpleWithStatus(error, response);
    }
    return data as unknown as HistoryItems[T][];
}

const hasDatasets = (target: AnyFetchTarget) => target.destination.type === "hdas";
const hasCollection = (target: AnyFetchTarget) => target.destination.type === "hdca";
const hasUnnamedCollection = (target: AnyFetchTarget) => hasCollection(target) && !("name" in target && target.name);

/** Whether an element stands for others, as folders and archives do. Landing requests have all keys, most of them null. */
const isContainer = (element: { elements?: unknown; items?: unknown; elements_from?: unknown; items_from?: unknown }) =>
    Boolean(element.elements || element.items || element.elements_from || element.items_from);

/** Whether only the running job creates some of the datasets, e.g. because it has to open an archive for them. */
const createsDatasetsInJob = (target: AnyFetchTarget) =>
    hasDatasets(target) && !("elements" in target && !target.elements.some(isContainer));

function toFailedImport({ hid, name }: { hid: number; name?: string | null }, reason?: string | null): FailedImport {
    return { hid, name: name ?? "", reason: reason || "Galaxy did not give a reason." };
}

async function checkDatasets(
    historyPart: HistoryPart,
    targets: AnyFetchTarget[],
    outputs: NonNullable<FetchDataResponse["outputs"]>,
): Promise<CheckedItems> {
    const listed = outputs.filter((item) => item.history_content_type === "dataset");
    const listedIds = new Set(listed.map(({ id }) => id));
    const includeUnlinked = targets.some(createsDatasetsInJob);

    const failed = await fetchItems(historyPart, "dataset", {
        filters: [["state-eq", "error"]],
        // Galaxy runs one or two queries per dataset for `creating_job`, so only ask for it if it is needed.
        keys: includeUnlinked ? "creating_job,misc_info" : "misc_info",
    });
    const ownFailed = failed.filter(({ id, creating_job }) => listedIds.has(id) || (includeUnlinked && !creating_job));
    const failedIds = new Set(ownFailed.map(({ id }) => id));

    // Galaxy lists a dataset for each element, in the same order. That of a folder or an archive stays empty.
    const elements = targets.flatMap((target) => (hasDatasets(target) && "elements" in target ? target.elements : []));
    const isPlaceholder = (index: number) => Boolean(elements[index] && isContainer(elements[index]));

    return {
        failures: ownFailed.map((dataset) => toFailedImport(dataset, dataset.misc_info)),
        someImported: listed.some(({ id }, index) => !failedIds.has(id) && !isPlaceholder(index)),
    };
}

async function checkCollections(
    historyPart: HistoryPart,
    targets: AnyFetchTarget[],
    jobId: string,
): Promise<CheckedItems> {
    const includeUnlinked = targets.some(hasUnnamedCollection);
    // Galaxy can't filter collections by the state "failed".
    const collections = await fetchItems(historyPart, "dataset_collection");
    const own = collections.filter(({ job_source_id, name }) =>
        job_source_id ? job_source_id === jobId : includeUnlinked && (!name || name === UNNAMED_COLLECTION),
    );
    const failed = own.filter(({ populated_state }) => populated_state === "failed");
    return {
        failures: failed.map((collection) => toFailedImport(collection, collection.populated_state_message)),
        someImported: failed.length < own.length,
    };
}

/** Whether there is an imported dataset among those that Galaxy doesn't link to a job. */
async function hasUnlinkedImport(historyPart: HistoryPart) {
    const filters: Filter[] = [["state-in", STATES.OK_STATES.join(",")]];
    for (let offset = 0; ; offset += PAGE_SIZE) {
        const options = { filters, keys: "creating_job", limit: PAGE_SIZE, offset };
        const datasets = await fetchItems(historyPart, "dataset", options);
        if (datasets.some(({ creating_job }) => !creating_job)) {
            return true;
        }
        if (datasets.length < PAGE_SIZE) {
            return false;
        }
    }
}

/**
 * Finds the datasets and collections that a fetch job failed to import.
 *
 * The job itself ends `ok` when a download fails, and only the dataset or collection says so. The fetch
 * response doesn't name every item (e.g. the datasets of an archive), so this asks the history for them.
 *
 * Galaxy doesn't link the items that only the running job creates to it. If the request leads to such items, all
 * of them that were added since count: those of an import running at the same time may be among them, but no
 * failure is missed.
 */
export async function fetchImportFailures(
    { history_id, targets }: FetchDataPayload,
    { outputs = [], output_collections = [] }: FetchDataResponse,
    job: { id: string; create_time: string },
): Promise<ImportFailures> {
    const hids = [...outputs, ...output_collections].map(({ hid }) => hid);
    const historyPart: HistoryPart = {
        historyId: history_id,
        sinceFilter: hids.length ? ["hid-ge", `${Math.min(...hids)}`] : ["create_time-ge", job.create_time],
    };

    const checks: Promise<CheckedItems>[] = [];
    if (targets.some(hasDatasets)) {
        checks.push(checkDatasets(historyPart, targets, outputs));
    }
    if (targets.some(hasCollection)) {
        checks.push(checkCollections(historyPart, targets, job.id));
    }
    const checked = await Promise.all(checks);

    const failures = checked.flatMap((items) => items.failures);
    if (failures.length === 0) {
        return { failures, partial: false };
    }
    const partial =
        checked.some((items) => items.someImported) ||
        (targets.some(createsDatasetsInJob) && (await hasUnlinkedImport(historyPart)));
    return { failures, partial };
}
