import { createTestingPinia } from "@pinia/testing";
import { getLocalVue, withPlugins } from "@tests/vitest/helpers";
import { mount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { expect, it, vi } from "vitest";

import { useServerMock } from "@/api/client/__mocks__";
import { useHistoryStore } from "@/stores/historyStore";

import CollectionCreatorIndex from "./CollectionCreatorIndex.vue";

const { server, http } = useServerMock();

it("keeps the sample sheet wizard when refreshing the history items fails", async () => {
    let refreshes = 0;
    server.use(
        http.get("/api/histories/{history_id}/contents", ({ response }) =>
            ++refreshes === 1
                ? response.untyped(Response.json([]))
                : response("5XX").json({ err_msg: "Bad Gateway", err_code: 0 }, { status: 502 }),
        ),
    );
    const history = { id: "history-1", name: "My history", update_time: "2027-01-01T00:00:00" };
    const pinia = createTestingPinia({
        createSpy: vi.fn,
        stubActions: false,
        initialState: { historyStore: { storedHistories: { "history-1": history } } },
    });
    const wrapper = mount(CollectionCreatorIndex as object, {
        props: { historyId: "history-1", collectionType: "sample_sheet", show: true, notModal: true },
        global: {
            ...withPlugins(getLocalVue(), pinia),
            stubs: { SampleSheetCollectionCreator: { template: "<div class='wizard' />" } },
        },
    });
    await flushPromises();
    const wizard = wrapper.find(".wizard").element;

    // Importing a sheet changes the history.
    vi.spyOn(console, "error").mockImplementation(() => {});
    useHistoryStore().storedHistories["history-1"]!.update_time = "2027-01-01T00:00:01";
    await flushPromises();

    expect(refreshes).toBe(2);
    expect(wrapper.find(".wizard").exists()).toBe(true);
    expect(wrapper.find(".wizard").element).toBe(wizard);
});
