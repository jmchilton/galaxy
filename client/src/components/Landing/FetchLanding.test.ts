import { createTestingPinia } from "@pinia/testing";
import { getLocalVue, withPlugins } from "@tests/vitest/helpers";
import { mockFetchImports, type MockHistoryItem } from "@tests/vitest/mockFetchImport";
import { enableAutoUnmount, mount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { setActivePinia } from "pinia";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useServerMock } from "@/api/client/__mocks__";
import type { FetchTargets } from "@/api/tools";

import FetchLanding from "./FetchLanding.vue";

// A form that is left mounted keeps polling its job during later tests.
enableAutoUnmount(afterEach);

const serverMock = useServerMock();

const SUCCESS = '[data-description="fetch landing success"]';

// Landing requests have the keys that weren't set too, as null.
const TARGETS = [
    {
        destination: { type: "hdas" },
        elements: [
            { src: "url", url: "https://example.org/1.txt", name: "1.txt", ext: "txt", items_from: null },
            { src: "url", url: "https://example.org/2.txt", name: "2.txt", ext: "txt", items_from: null },
        ],
    },
] as unknown as FetchTargets;

function dataset(hid: number, state = "ok"): MockHistoryItem {
    const misc_info = state === "error" ? `Failed to fetch url: 504 for ${hid}.txt` : undefined;
    return {
        id: `hda-${hid}`,
        hid,
        name: `${hid}.txt`,
        history_content_type: "dataset",
        state,
        misc_info,
        creating_job: "job-1",
    };
}

async function mountAndImport(targets = TARGETS) {
    const pinia = createTestingPinia({
        createSpy: vi.fn,
        stubActions: false,
        initialState: {
            historyStore: {
                storedCurrentHistoryId: "history-1",
                storedHistories: { "history-1": { id: "history-1" } },
            },
        },
    });
    setActivePinia(pinia);
    const wrapper = mount(FetchLanding as object, {
        props: { targets },
        global: { ...withPlugins(getLocalVue(true), pinia), stubs: { FetchGrid: FetchGridStub } },
    });
    await flushPromises();
    await wrapper.find("#execute").trigger("click");
    await flushPromises();
    return wrapper;
}

const FetchGridStub = {
    props: ["target"],
    methods: {
        asTarget() {
            return (this as unknown as { target: unknown }).target;
        },
    },
    template: "<div class='fetch-grid' />",
};

const FAILURES = '[data-description="fetch failures"]';
const ARCHIVE = { destination: { type: "hdas" }, elements_from: "archive", src: "url", url: "https://a.org/a.zip" };
const FOLDER = {
    destination: { type: "hdas" },
    elements: [{ name: "folder", elements: [{ src: "url", url: "https://example.org/1.txt", name: "1.txt" }] }],
};
const UNNAMED_LIST = { destination: { type: "hdca" }, collection_type: "list", elements: [] };

function failedCollection(hid: number, name: string | null, job_source_id: string | null): MockHistoryItem {
    return {
        id: `hdca-${hid}`,
        hid,
        name,
        history_content_type: "dataset_collection",
        populated_state: "failed",
        populated_state_message: `504 for ${name}`,
        job_source_id,
    };
}

describe("FetchLanding", () => {
    it("waits while the import job is running", async () => {
        mockFetchImports(serverMock, { jobState: "running", items: [dataset(1), dataset(2)] });
        const wrapper = await mountAndImport();
        // Returning to the browser tab polls right away.
        document.dispatchEvent(new Event("visibilitychange"));
        await flushPromises();
        expect(wrapper.find(SUCCESS).exists()).toBe(false);
        expect(wrapper.text()).toContain("Importing data");
    });

    it("reports an import job that fails", async () => {
        mockFetchImports(serverMock, { jobState: "error" });
        const wrapper = await mountAndImport();
        expect(wrapper.find(SUCCESS).exists()).toBe(false);
        expect(wrapper.text()).toContain("Error importing data: Unknown error encountered while running");
    });

    it("finds failures that the fetch response doesn't name, and only those of its own job", async () => {
        const requests = mockFetchImports(serverMock, {
            items: [
                { ...dataset(1, "error"), creating_job: "another-job" },
                { ...dataset(2, "error"), name: "from archive", creating_job: null },
                failedCollection(3, "tool output", "another-job"),
                failedCollection(4, "unnamed collection", null),
                failedCollection(5, null, null),
            ],
            named: [],
        });
        const wrapper = await mountAndImport([ARCHIVE, UNNAMED_LIST] as unknown as FetchTargets);

        const listed = wrapper.findAll(`${FAILURES} li strong`).map((item) => item.text());
        expect(listed).toEqual(["2: from archive", "4: unnamed collection", "5:"]);
        expect(wrapper.find(FAILURES).text()).toContain("The data could not be imported");
        expect(requests.contents.every((url) => url.searchParams.getAll("q").includes("create_time-ge"))).toBe(true);
    });

    it("doesn't take the empty dataset of a folder for imported data", async () => {
        const folder = { ...dataset(1), name: "folder" };
        // Galaxy doesn't use the name of a dataset in a folder if it can't be imported.
        const failed = { ...dataset(2, "error"), name: "Unnamed dataset", creating_job: null };
        mockFetchImports(serverMock, { items: [folder, failed], named: [folder] });
        const wrapper = await mountAndImport([FOLDER] as unknown as FetchTargets);

        expect(wrapper.find(SUCCESS).exists()).toBe(false);
        const failures = wrapper.find(FAILURES).text();
        expect(failures).toContain("The data could not be imported");
        expect(failures).toContain("2: Unnamed dataset");
        expect(wrapper.find("#execute").attributes("aria-disabled")).not.toBe("true");
    });

    it("finds data that an archive did import among the datasets of other jobs", async () => {
        const ofOtherJob = Array.from({ length: 60 }, (_, index) => ({ ...dataset(index + 1), creating_job: "job-x" }));
        const failed = { ...dataset(61, "error"), creating_job: null };
        const items = [...ofOtherJob, failed, { ...dataset(62), creating_job: null }];
        const requests = mockFetchImports(serverMock, { items, named: [] });
        const wrapper = await mountAndImport([ARCHIVE] as unknown as FetchTargets);

        expect(wrapper.find(FAILURES).text()).toContain("Some of the data could not be imported");
        // The list can be long, so apart from the failures it is read in pages.
        expect(requests.contents.map((url) => url.searchParams.get("limit"))).toEqual([null, "50", "50"]);
    });

    it("leaves out unlinked failures when the response names everything that was requested", async () => {
        const requests = mockFetchImports(serverMock, {
            items: [dataset(1), dataset(2), { ...dataset(3, "error"), creating_job: null }],
            named: [dataset(1), dataset(2)],
        });
        const wrapper = await mountAndImport();
        expect(wrapper.find(SUCCESS).exists()).toBe(true);
        // One small request: only failed datasets, and without the key that costs Galaxy a query for each of them.
        expect(requests.contents).toHaveLength(1);
        expect(requests.contents[0]!.searchParams.getAll("q")).toContain("state-eq");
        expect(requests.contents[0]!.searchParams.get("keys")).toBe("misc_info");
    });

    it("doesn't offer another import if it may not check the first one", async () => {
        mockFetchImports(serverMock, { items: [dataset(1), dataset(2)] });
        serverMock.server.use(
            serverMock.http.get("/api/histories/{history_id}/contents", ({ response }) =>
                response("4XX").json({ err_msg: "You are not logged in", err_code: 0 }, { status: 403 }),
            ),
        );
        const wrapper = await mountAndImport();
        expect(wrapper.text()).toContain("look for the data in your history. You are not logged in");
        expect(wrapper.text()).not.toContain("Error importing data");
        expect(wrapper.find("#execute").attributes("aria-disabled")).toBe("true");
    });

    it("shows why Galaxy refused the request", async () => {
        serverMock.server.use(
            serverMock.http.post("/api/tools/fetch", ({ response }) =>
                response("4XX").json({ err_msg: "URL is not allowed", err_code: 400008 }, { status: 400 }),
            ),
        );
        const wrapper = await mountAndImport();
        expect(wrapper.text()).toContain("Error importing data: URL is not allowed");
        expect(wrapper.find("#execute").attributes("aria-disabled")).not.toBe("true");
    });
});
