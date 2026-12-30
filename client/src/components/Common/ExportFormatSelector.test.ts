import { getLocalVue } from "@tests/vitest/helpers";
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import { AVAILABLE_INVOCATION_EXPORT_PLUGINS } from "@/components/Workflow/Invocation/Export/Plugins";

import ExportFormatSelector from "./ExportFormatSelector.vue";

const localVue = getLocalVue();

function mountSelector(modelValue = "tgz") {
    return mount(ExportFormatSelector as object, {
        propsData: { plugins: [...AVAILABLE_INVOCATION_EXPORT_PLUGINS.values()], modelValue },
        localVue,
    });
}

describe("ExportFormatSelector", () => {
    it.each([".card-title", ".card-body", "img"])("picks a format once by a click on its card's %s", async (part) => {
        const wrapper = mountSelector();
        await wrapper.get(`[data-export-format='rocrate.zip'] ${part}`).trigger("click");
        expect(wrapper.emitted("update:model-value")).toEqual([["rocrate.zip"]]);
    });

    it("marks the current format", () => {
        const wrapper = mountSelector("tgz");
        expect(wrapper.get("[data-export-format='tgz']").classes()).toContain("border-primary");
        expect(wrapper.get("[data-export-format='rocrate.zip']").classes()).not.toContain("border-primary");
    });
});
