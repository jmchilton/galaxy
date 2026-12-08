import { createTestingPinia } from "@pinia/testing";
import { getLocalVue, withPlugins } from "@tests/vitest/helpers";
import { mount, type VueWrapper } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { h, onMounted, type SetupContext } from "vue";

import { useServerMock } from "@/api/client/__mocks__";

import SampleSheetWizard from "./SampleSheetWizard.vue";

vi.mock("./sheet/SampleSheetGrid.vue", () => ({
    default: {
        name: "SampleSheetGrid",
        props: ["initialElements"],
        emits: ["on-fetch-target", "on-collection-create-payload"],
        setup(_props: unknown, { emit }: SetupContext) {
            return () =>
                h("div", [
                    h("button", { class: "grid-import", onClick: () => emit("on-fetch-target", FETCH_TARGET) }),
                    h("button", {
                        class: "grid-create",
                        onClick: () => emit("on-collection-create-payload", { name: "my sheet" }),
                    }),
                ]);
        },
    },
}));

const localVue = getLocalVue(true);

const FETCH_TARGET = {
    destination: { type: "hdca" },
    collection_type: "sample_sheet",
    name: "my sheet",
    elements: [{ src: "url", url: "https://example.org/sample1.fastq", name: "sample1" }],
};

const BASE = "https://zenodo.org/records/13987631/files";
const SAMPLES = ["SRR5085167", "SRR5085168", "SRR5085169", "SRR5085170"];

function forwardUri(sample: string) {
    return `${BASE}/${sample}_forward.fastqsanger.gz`;
}

function reverseUri(sample: string) {
    return `${BASE}/${sample}_reverse.fastqsanger.gz`;
}

const PasteDataStub = {
    emits: ["onChange"],
    setup(_props: unknown, { emit }: SetupContext) {
        onMounted(() => emit("onChange", [["https://example.org/sample1.fastq"]]));
        return () => h("div");
    },
};

const { server, http } = useServerMock();

/** Serves one fetch per import: import N creates `hdca-N` with a job `job-N` that ends in `jobStates[N - 1]`. */
function serveFetchJobs(...jobStates: string[]) {
    let fetchCount = 0;
    server.use(
        http.post("/api/tools/fetch", ({ response }) => {
            fetchCount++;
            return response.untyped(
                Response.json({
                    jobs: [{ id: `job-${fetchCount}` }],
                    outputs: [],
                    output_collections: [{ id: `hdca-${fetchCount}`, name: "my sheet", hid: 3, output_name: "output" }],
                }),
            );
        }),
        http.get("/api/jobs/{job_id}", ({ params, response }) => {
            const jobNumber = Number(params.job_id.replace("job-", ""));
            return response.untyped(Response.json({ id: params.job_id, state: jobStates[jobNumber - 1], stderr: "" }));
        }),
        http.get("/api/dataset_collections/{hdca_id}", ({ params, response }) =>
            response.untyped(Response.json({ id: params.hdca_id, populated_state: "ok" })),
        ),
    );
}

function mountWizard(collectionType: string, stubs = {}) {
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
    return mount(SampleSheetWizard as object, {
        props: {
            collectionType,
            fileSourcesConfigured: false,
            extendedCollectionType: { columnDefinitions: [] },
        },
        global: { ...withPlugins(localVue, pinia), stubs },
    });
}

async function mountAtFillGrid() {
    const wrapper = mountWizard("sample_sheet", { PasteData: PasteDataStub });
    await wrapper.find('[data-import-source-from="pasted_table"]').trigger("click");
    await wrapper.find(".go-next-btn").trigger("click");
    await flushPromises();
    await wrapper.find(".go-next-btn").trigger("click");
    await flushPromises();
    return wrapper;
}

async function clickNext(wrapper: VueWrapper) {
    await wrapper.find(".go-next-btn").trigger("click");
}

async function pasteTable(wrapper: VueWrapper, content: string) {
    await wrapper.find("[data-import-source-from='pasted_table']").trigger("click");
    await clickNext(wrapper);
    await wrapper.find(".paste-data textarea").setValue(content);
    await clickNext(wrapper);
}

function gridInitialElements(wrapper: VueWrapper) {
    const grid = wrapper.findComponent({ name: "SampleSheetGrid" });
    expect(grid.exists()).toBe(true);
    return grid.props("initialElements");
}

describe("SampleSheetWizard", () => {
    beforeEach(() => {
        vi.clearAllMocks();
    });

    it("emits the fetched collection while its import job is still running", async () => {
        serveFetchJobs("running");
        const wrapper = await mountAtFillGrid();

        await wrapper.find(".grid-import").trigger("click");
        await flushPromises();

        expect(wrapper.emitted("created-collection")).toEqual([[expect.objectContaining({ id: "hdca-1" })]]);
        expect(wrapper.find('[data-description="collection importing"]').exists()).toBe(true);
        expect(wrapper.find('[data-description="collection created"]').exists()).toBe(false);
        expect(wrapper.emitted("failed-collection")).toBeUndefined();
    });

    it("reports the collection as failed when its import job fails", async () => {
        serveFetchJobs("error");
        const wrapper = await mountAtFillGrid();

        await wrapper.find(".grid-import").trigger("click");
        await flushPromises();

        expect(wrapper.emitted("created-collection")).toEqual([[expect.objectContaining({ id: "hdca-1" })]]);
        expect(wrapper.emitted("failed-collection")).toEqual([["hdca-1"]]);
        expect(wrapper.find('[data-description="collection importing"]').exists()).toBe(false);
        expect(wrapper.text()).toContain("Failed to create sample sheet collection");
    });

    it("keeps the importing collection when one status poll of its job fails", async () => {
        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
        try {
            serveFetchJobs("error");
            let jobPolls = 0;
            server.use(
                http.get("/api/jobs/{job_id}", ({ params, response }) =>
                    ++jobPolls === 1
                        ? response.untyped(Response.json({ err_msg: "Bad Gateway", err_code: 0 }, { status: 502 }))
                        : response.untyped(Response.json({ id: params.job_id, state: "error", stderr: "" })),
                ),
            );
            const wrapper = await mountAtFillGrid();

            await wrapper.find(".grid-import").trigger("click");
            await flushPromises();

            expect(jobPolls).toBe(1);
            expect(wrapper.find('[data-description="collection importing"]').exists()).toBe(true);
            expect(wrapper.emitted("failed-collection")).toBeUndefined();

            // The watcher polls again and the job has now failed for good.
            await vi.advanceTimersByTimeAsync(3000);
            await flushPromises();

            expect(jobPolls).toBe(2);
            expect(wrapper.emitted("failed-collection")).toEqual([["hdca-1"]]);
            expect(wrapper.find('[data-description="collection importing"]').exists()).toBe(false);
        } finally {
            vi.useRealTimers();
        }
    });

    it("stops polling the import job once the wizard is unmounted", async () => {
        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
        try {
            let jobPolls = 0;
            serveFetchJobs("running");
            server.use(
                http.get("/api/jobs/{job_id}", ({ params, response }) => {
                    jobPolls++;
                    return response.untyped(Response.json({ id: params.job_id, state: "running", stderr: "" }));
                }),
            );
            const wrapper = await mountAtFillGrid();
            await wrapper.find(".grid-import").trigger("click");
            await flushPromises();
            const pollsWhileMounted = jobPolls;
            expect(pollsWhileMounted).toBeGreaterThan(0);

            wrapper.unmount();
            await vi.advanceTimersByTimeAsync(30000);
            await flushPromises();

            expect(jobPolls).toBe(pollsWhileMounted);
        } finally {
            vi.useRealTimers();
        }
    });

    it("reports each failed import when the import is retried with the same error", async () => {
        serveFetchJobs("error", "error");
        const wrapper = await mountAtFillGrid();

        await wrapper.find(".grid-import").trigger("click");
        await flushPromises();
        await wrapper.find(".grid-import").trigger("click");
        await flushPromises();

        expect(wrapper.emitted("failed-collection")).toEqual([["hdca-1"], ["hdca-2"]]);
    });

    it("clears the previous failure when a retried import succeeds", async () => {
        serveFetchJobs("error", "ok");
        const wrapper = await mountAtFillGrid();

        await wrapper.find(".grid-import").trigger("click");
        await flushPromises();
        expect(wrapper.text()).toContain("Failed to create sample sheet collection");
        await wrapper.find(".grid-import").trigger("click");
        await flushPromises();

        expect(wrapper.find('[data-description="collection created"]').exists()).toBe(true);
        expect(wrapper.text()).not.toContain("Failed to create sample sheet collection");
    });

    it("clears the previous failure when a retried collection create succeeds", async () => {
        let createCalls = 0;
        server.use(
            http.post("/api/dataset_collections", ({ response }) =>
                ++createCalls === 1
                    ? response.untyped(Response.json({ err_msg: "boom", err_code: 0 }, { status: 500 }))
                    : response.untyped(Response.json({ id: "hdca-1", name: "my sheet" })),
            ),
        );
        const wrapper = await mountAtFillGrid();

        await wrapper.find(".grid-create").trigger("click");
        await flushPromises();
        expect(wrapper.text()).toContain("Failed to create sample sheet collection");
        await wrapper.find(".grid-create").trigger("click");
        await flushPromises();

        expect(wrapper.find('[data-description="collection created"]').exists()).toBe(true);
        expect(wrapper.text()).not.toContain("Failed to create sample sheet collection");
    });

    it("fills the sheet with pairs found by custom auto-pairing filters", async () => {
        const wrapper = mountWizard("sample_sheet:paired");
        const uris = SAMPLES.flatMap((sample) => [forwardUri(sample), reverseUri(sample)]);
        await pasteTable(wrapper, uris.join("\n"));

        expect(wrapper.find("[data-description='auto pairing']").exists()).toBe(true);
        const filterInputs = wrapper.findAll("[data-description='auto pairing'] input");
        await filterInputs[0]!.setValue("_forward");
        await filterInputs[1]!.setValue("_reverse");
        expect(wrapper.find(".summary-text").text()).toContain("Auto-matched 4 pair(s)");
        await clickNext(wrapper);

        expect(gridInitialElements(wrapper)).toEqual(
            SAMPLES.map((sample) => [forwardUri(sample), reverseUri(sample), sample]),
        );

        await wrapper.find(".go-back-btn").trigger("click");
        expect(wrapper.find("[data-description='auto pairing']").exists()).toBe(true);
        expect(wrapper.find(".summary-text").text()).toContain("Auto-matched 4 pair(s)");
    });

    it("fills the sheet with a pasted two-column table as is", async () => {
        const wrapper = mountWizard("sample_sheet:paired");
        const rows = SAMPLES.map((sample) => `${forwardUri(sample)}\t${reverseUri(sample)}`);
        await pasteTable(wrapper, rows.join("\n"));

        expect(gridInitialElements(wrapper)).toEqual(SAMPLES.map((sample) => [forwardUri(sample), reverseUri(sample)]));
    });
});
