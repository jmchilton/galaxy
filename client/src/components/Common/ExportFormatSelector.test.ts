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

    it("picks a format once with its card's button", async () => {
        const wrapper = mountSelector();
        await wrapper.get("[data-export-format='rocrate.zip'] button").trigger("click");
        expect(wrapper.emitted("update:model-value")).toEqual([["rocrate.zip"]]);
    });

    it("names and describes each card's button, and says which is pressed", () => {
        const wrapper = mountSelector("tgz");
        const buttons = wrapper.findAll("button").map((button) => button.attributes());
        expect(buttons.map((button) => [button["aria-label"], button["aria-pressed"]])).toEqual([
            ["Research Object Crate", "false"],
            ["BioCompute Object", "false"],
            ["Compressed File", "true"],
        ]);
        expect(wrapper.get(`[id='${buttons[2]?.["aria-describedby"]}']`).text()).toContain(
            "Export the invocation to a compressed File",
        );
    });

    it("doesn't pick a format when its link is followed", async () => {
        const wrapper = mountSelector();
        await wrapper.get("[data-export-format='rocrate.zip'] a b").trigger("click");
        expect(wrapper.emitted("update:model-value")).toBeUndefined();
    });
});
