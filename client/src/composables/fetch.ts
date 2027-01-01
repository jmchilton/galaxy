import { onScopeDispose, shallowRef, watch } from "vue";

import { type FailedImport, fetchImportFailures } from "@/api/fetchImports";
import { ERROR_STATES, type ShowFullJobResponse, TERMINAL_STATES } from "@/api/jobs";
import {
    type FetchDataPayload,
    type FetchDataResponse,
    fetchDatasetsToResponse,
    fetchJobErrorMessage,
    fetchResponseToJobId,
} from "@/api/tools";
import { useResourceWatcher } from "@/composables/resourceWatcher";
import { useJobStore } from "@/stores/jobStore";
import { ApiError, errorMessageAsString, isRetryableApiError } from "@/utils/simple-error";

/** An import that failed for good, or that can't be checked for good. */
export interface FailedFetch {
    status: "failed";
    /** Why, in one text. */
    reason: string;
    /** The datasets and collections that failed, each with its own reason. Empty if `reason` is about the whole import. */
    failures: FailedImport[];
    /** Whether data of the import is in the history, or may be. Importing again could duplicate it. */
    mayHaveData: boolean;
}

/** How far an import is. A `warning` says why that can't be checked at the moment, which is tried again. */
export type FetchState =
    | { status: "idle" }
    | { status: "waiting"; warning?: string }
    | { status: "imported" }
    | FailedFetch;

/** A request that Galaxy accepted. */
interface AcceptedFetch {
    payload: FetchDataPayload;
    response: FetchDataResponse;
    /** Only set once it has ended, as it isn't read again then. */
    endedJob?: ShowFullJobResponse;
}

/** Whether asking again can't help, e.g. because the user was logged out. Server and network errors may pass. */
function isPermanentError(error: unknown) {
    return error instanceof ApiError && !isRetryableApiError(error);
}

function failedAsAWhole(reason: string): FailedFetch {
    return { status: "failed", reason, failures: [], mayHaveData: false };
}

/** Galaxy accepted the import, but won't say what became of it. */
function uncheckable(reason: string): FailedFetch {
    return { status: "failed", reason, failures: [], mayHaveData: true };
}

/** The job ends `ok` even if its downloads fail, so the datasets and collections it created are checked too. */
async function fetchFinalState(
    payload: FetchDataPayload,
    response: FetchDataResponse,
    job: ShowFullJobResponse,
): Promise<FetchState> {
    const jobError = ERROR_STATES.includes(job.state) && fetchJobErrorMessage(job);
    if (jobError) {
        return failedAsAWhole(jobError);
    }
    const { failures, partial } = await fetchImportFailures(payload, response, job);
    if (failures.length > 0) {
        const reason = failures.map(({ reason }) => reason).join("\n");
        return { status: "failed", reason, failures, mayHaveData: partial };
    }
    return { status: "imported" };
}

/** Sends a fetch request and follows it in `fetchState` until its data is imported. */
export function useFetchJobMonitor() {
    const jobStore = useJobStore();
    const fetchState = shallowRef<FetchState>({ status: "idle" });
    /** What is polled. */
    const acceptedFetch = shallowRef<AcceptedFetch | undefined>(undefined);

    /** Returns the response as soon as Galaxy accepts the request, or nothing if it doesn't. */
    async function fetchAndWatch(payload: FetchDataPayload): Promise<FetchDataResponse | undefined> {
        acceptedFetch.value = undefined;
        fetchState.value = { status: "waiting" };
        try {
            const response = await fetchDatasetsToResponse(payload);
            acceptedFetch.value = { payload, response };
            return response;
        } catch (e) {
            fetchState.value = failedAsAWhole(errorMessageAsString(e));
            return undefined;
        }
    }

    async function fetchEndedJob(id: string) {
        const job = await jobStore.fetchJob({ id });
        const error = jobStore.getJobLoadError(id);
        if (error) {
            throw error;
        }
        return job && TERMINAL_STATES.includes(job.state) ? job : undefined;
    }

    async function fetchCurrentState(accepted: AcceptedFetch): Promise<FetchState> {
        const { payload, response } = accepted;
        try {
            accepted.endedJob ??= await fetchEndedJob(fetchResponseToJobId(response));
            return accepted.endedJob
                ? await fetchFinalState(payload, response, accepted.endedJob)
                : { status: "waiting" };
        } catch (e) {
            const reason = errorMessageAsString(e);
            return isPermanentError(e)
                ? uncheckable(`Could not check the import, so look for the data in your history. ${reason}`)
                : { status: "waiting", warning: `Could not check the import, trying again. ${reason}` };
        }
    }

    // Not the poll of the job store, as that gives up after a few server errors. An import can outlast those.
    const { startWatchingResource, stopWatchingResource, dispose } = useResourceWatcher(async () => {
        const accepted = acceptedFetch.value;
        if (!accepted) {
            // The watcher also starts by itself when the browser tab becomes visible.
            stopWatchingResource();
            return;
        }
        const state = await fetchCurrentState(accepted);
        if (acceptedFetch.value !== accepted) {
            return; // Another import was started meanwhile.
        }
        fetchState.value = state;
        if (state.status !== "waiting") {
            acceptedFetch.value = undefined;
        }
    });
    onScopeDispose(dispose);

    watch(acceptedFetch, (accepted) => (accepted ? startWatchingResource() : stopWatchingResource()));

    return { fetchAndWatch, fetchState };
}
