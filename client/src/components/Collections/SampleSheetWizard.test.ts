import { createTestingPinia } from "@pinia/testing";
import { getLocalVue, withPlugins } from "@tests/vitest/helpers";
import { mount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { h, onMounted, type SetupContext } from "vue";

import { useServerMock } from "@/api/client/__mocks__";

import SampleSheetWizard from "./SampleSheetWizard.vue";

vi.mock("@/stores/historyStore", async () => {
    const { ref } = await import("vue");
    return { useHistoryStore: () => ({ currentHistoryId: ref("history-1") }) };
});

const localVue = getLocalVue(true);

const FETCH_TARGET = {
    destination: { type: "hdca" },
    collection_type: "sample_sheet",
    name: "my sheet",
    elements: [{ src: "url", url: "https://example.org/sample1.fastq", name: "sample1" }],
};

const PasteDataStub = {
    emits: ["onChange"],
    setup(_props: unknown, { emit }: SetupContext) {
        onMounted(() => emit("onChange", [["https://example.org/sample1.fastq"]]));
        return () => h("div");
    },
};

const SampleSheetGridStub = {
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
    );
}

async function mountAtFillGrid() {
    const pinia = createTestingPinia({ createSpy: vi.fn, stubActions: false });
    setActivePinia(pinia);
    const wrapper = mount(SampleSheetWizard as object, {
        props: {
            collectionType: "sample_sheet",
            fileSourcesConfigured: false,
            extendedCollectionType: { columnDefinitions: [] },
        },
        global: {
            ...withPlugins(localVue, pinia),
            stubs: { PasteData: PasteDataStub, SampleSheetGrid: SampleSheetGridStub },
        },
    });
    await wrapper.find('[data-import-source-from="pasted_table"]').trigger("click");
    await wrapper.find(".go-next-btn").trigger("click");
    await flushPromises();
    await wrapper.find(".go-next-btn").trigger("click");
    await flushPromises();
    return wrapper;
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
});
