import { omit } from "lodash";

import type { useServerMock } from "@/api/client/__mocks__";

/** A dataset or collection in the mocked history, as its contents API lists it. */
export interface MockHistoryItem {
    id: string;
    hid: number;
    name: string | null;
    history_content_type: "dataset" | "dataset_collection";
    /** State of a dataset */
    state?: string;
    misc_info?: string;
    /** Null for a dataset that only the running job created. */
    creating_job?: string | null;
    /** State of a collection */
    populated_state?: string;
    populated_state_message?: string;
    job_source_id?: string | null;
}

interface MockImport {
    jobState?: string;
    /** The history after the import. */
    items?: MockHistoryItem[];
    /** The items that the fetch response names, all of them by default. */
    named?: MockHistoryItem[];
}

/** What the contents API leaves out unless the request has it in `keys`. */
const EXTRA_KEYS = ["creating_job", "misc_info"];

/**
 * Serves fetch requests: request N gets the job `job-N`, which ends as the Nth import says. The responses are
 * like those in the API test `test_fetch_reports_failed_downloads_on_items`, but the history has nothing that is
 * older than the import, so the `create_time-ge` filter is ignored.
 */
export function mockFetchImports({ server, http }: ReturnType<typeof useServerMock>, ...imports: MockImport[]) {
    let current = 0;
    const requests = { contents: [] as URL[] };
    const items = () => imports[current - 1]?.items ?? [];
    server.use(
        http.post("/api/tools/fetch", ({ response }) => {
            current++;
            const named = imports[current - 1]?.named ?? items();
            return response.untyped(
                Response.json({
                    jobs: [{ id: `job-${current}` }],
                    // Has the collections too.
                    outputs: named,
                    output_collections: named.filter((item) => item.history_content_type === "dataset_collection"),
                }),
            );
        }),
        http.get("/api/jobs/{job_id}", ({ params, response }) => {
            const { jobState = "ok" } = imports[Number(params.job_id.replace("job-", "")) - 1] ?? {};
            const job = { id: params.job_id, state: jobState, stderr: "", create_time: "2027-01-01T00:00:00.000000" };
            return response.untyped(Response.json(job));
        }),
        http.get("/api/histories/{history_id}/contents", ({ request, response }) => {
            const url = new URL(request.url);
            requests.contents.push(url);
            const values = url.searchParams.getAll("qv");
            const filters = Object.fromEntries(url.searchParams.getAll("q").map((q, index) => [q, values[index]]));
            const keys = url.searchParams.get("keys")?.split(",") ?? [];
            const hiddenKeys = EXTRA_KEYS.filter((key) => !keys.includes(key));
            const states = (filters["state-eq"] ?? filters["state-in"])?.split(",");
            const found = items().filter(
                (item) =>
                    item.history_content_type === filters["history_content_type-eq"] &&
                    item.hid >= Number(filters["hid-ge"] ?? 0) &&
                    (!states || states.includes(item.state ?? "")),
            );
            const offset = Number(url.searchParams.get("offset") ?? 0);
            const page = found.slice(offset, offset + Number(url.searchParams.get("limit") ?? found.length));
            return response.untyped(Response.json(page.map((item) => omit(item, hiddenKeys))));
        }),
    );
    return requests;
}
