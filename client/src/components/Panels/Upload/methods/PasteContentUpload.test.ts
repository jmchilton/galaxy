import { createTestingPinia } from "@pinia/testing";
import { getLocalVue, withPlugins } from "@tests/vitest/helpers";
import { mount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { describe, expect, it, vi } from "vitest";

import { HttpResponse, useServerMock } from "@/api/client/__mocks__";

import PasteContentUpload from "./PasteContentUpload.vue";

const localVue = getLocalVue();
const { server, http } = useServerMock();

describe("PasteContentUpload", () => {
    it("doesn't count texts without content as files of the collection", async () => {
        server.use(http.untyped.get("/api/*", () => HttpResponse.json([])));
        const wrapper = mount(PasteContentUpload as object, {
            props: { method: { id: "paste-content" }, targetHistoryId: "history_1", transient: true },
            global: withPlugins(localVue, createTestingPinia({ createSpy: vi.fn, stubActions: false })),
        });
        await flushPromises();

        await wrapper.find('[data-test-id="paste-content-textarea-1"]').setValue("forward reads");
        const addButton = wrapper
            .findAll("button, a")
            .filter((button) => button.text().includes("Add Another Dataset"));
        await addButton.at(0)!.trigger("click");
        await flushPromises();
        expect(wrapper.find('[data-test-id="paste-content-textarea-2"]').exists()).toBe(true);

        await wrapper.find('[data-test-id="collection-toggle"] input').setValue(true);
        await wrapper.find("#collection-name-input").setValue("Pairs");
        await wrapper.find("#collection-type-select").setValue("list:paired");
        expect(wrapper.text()).toContain("List of pairs requires at least 2 files");
        expect(wrapper.emitted("ready")!.at(-1)).toEqual([false]);

        await wrapper.find('[data-test-id="paste-content-textarea-2"]').setValue("reverse reads");
        expect(wrapper.emitted("ready")!.at(-1)).toEqual([true]);
    });
});
