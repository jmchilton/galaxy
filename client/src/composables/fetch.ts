import { onScopeDispose, shallowRef, watch } from "vue";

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
import { errorMessageAsString } from "@/utils/simple-error";

/** How far an import is. */
export type FetchState =
    | { status: "idle" }
    | { status: "waiting" }
    | { status: "imported" }
    | { status: "failed"; reason: string };

function finalState(job: ShowFullJobResponse): FetchState {
    const jobError = ERROR_STATES.includes(job.state) && fetchJobErrorMessage(job);
    return jobError ? { status: "failed", reason: jobError } : { status: "imported" };
}

/** Sends a fetch request and follows its job in `fetchState` until that has ended. */
export function useFetchJobMonitor() {
    const jobStore = useJobStore();
    const fetchState = shallowRef<FetchState>({ status: "idle" });
    /** What is polled. */
    const jobId = shallowRef<string | undefined>(undefined);

    /** Returns the response as soon as Galaxy accepts the request, or nothing if it doesn't. */
    async function fetchAndWatch(payload: FetchDataPayload): Promise<FetchDataResponse | undefined> {
        jobId.value = undefined;
        fetchState.value = { status: "waiting" };
        try {
            const response = await fetchDatasetsToResponse(payload);
            jobId.value = fetchResponseToJobId(response);
            return response;
        } catch (e) {
            fetchState.value = { status: "failed", reason: `Error importing data: ${errorMessageAsString(e)}` };
            return undefined;
        }
    }

    // Not the poll of the job store, as that gives up after a few server errors. An import can outlast those.
    const { startWatchingResource, stopWatchingResource, dispose } = useResourceWatcher(async () => {
        const id = jobId.value;
        if (!id) {
            // The watcher also starts by itself when the browser tab becomes visible.
            stopWatchingResource();
            return;
        }
        // Returns nothing if the request fails, which is then tried again.
        const job = await jobStore.fetchJob({ id });
        if (jobId.value !== id) {
            return; // Another import was started meanwhile.
        }
        if (job && TERMINAL_STATES.includes(job.state)) {
            fetchState.value = finalState(job);
            jobId.value = undefined;
        }
    });
    onScopeDispose(dispose);

    watch(jobId, (id) => (id ? startWatchingResource() : stopWatchingResource()));

    return { fetchAndWatch, fetchState };
}
