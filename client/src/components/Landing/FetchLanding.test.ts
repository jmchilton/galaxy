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
});
