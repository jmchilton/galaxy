import { createTestingPinia } from "@pinia/testing";
import { getLocalVue, withPlugins } from "@tests/vitest/helpers";
import { mount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { describe, expect, it, vi } from "vitest";
import { ref } from "vue";

import CollectionCreatorIndex from "./CollectionCreatorIndex.vue";

const historyItemsError = ref<string | null>(null);

vi.mock("@/composables/useHistoryDatasets", () => ({
    useHistoryDatasets: () => ({
        datasets: ref([]),
        isFetching: ref(false),
        error: historyItemsError,
        initialFetchDone: ref(true),
        history: ref(null),
    }),
}));

describe("CollectionCreatorIndex", () => {
    it("keeps the sample sheet wizard when refreshing the history items fails", async () => {
        const unmounted = vi.fn();
        const pinia = createTestingPinia({ createSpy: vi.fn });
        const wrapper = mount(CollectionCreatorIndex as object, {
            props: { historyId: "history-1", collectionType: "sample_sheet", show: true, notModal: true },
            global: {
                ...withPlugins(getLocalVue(), pinia),
                stubs: { SampleSheetCollectionCreator: { template: "<div class='wizard' />", unmounted } },
            },
        });
        expect(wrapper.find(".wizard").exists()).toBe(true);

        historyItemsError.value = "Bad Gateway";
        await flushPromises();

        expect(wrapper.find(".wizard").exists()).toBe(true);
        expect(unmounted).not.toHaveBeenCalled();
    });
});
