import { getLocalVue } from "@tests/vitest/helpers";
import { mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";

import BuildFileSetWizard from "./BuildFileSetWizard.vue";

describe("BuildFileSetWizard", () => {
    it("opens the file browser when the workbook upload icon in the title is clicked", async () => {
        const wrapper = mount(BuildFileSetWizard as object, {
            props: { fileSourcesConfigured: false, mode: "standalone" },
            global: getLocalVue(),
        });
        const fileInput = wrapper.get<HTMLInputElement>('[data-description="workbook shortcut file input"]');
        const openFileBrowser = vi.spyOn(fileInput.element, "click").mockImplementation(() => {});

        await wrapper.get("svg.workbook-upload-helper").trigger("click");

        expect(openFileBrowser).toHaveBeenCalledTimes(1);
    });

    it("can't go back while the rule builder imports, as that would discard the rules", async () => {
        const wrapper = mount(BuildFileSetWizard as object, {
            props: { fileSourcesConfigured: false, mode: "standalone" },
            global: {
                ...getLocalVue(),
                stubs: { RuleCollectionBuilder: { name: "RuleCollectionBuilder", template: "<div />" } },
            },
        });
        (wrapper.vm as unknown as { wizard: { goTo: (step: string) => void } }).wizard.goTo("rule-builder");
        await nextTick();
        const builder = wrapper.getComponent({ name: "RuleCollectionBuilder" });
        const isBackDisabled = () => wrapper.get<HTMLButtonElement>(".go-back-btn").element.disabled;

        builder.vm.$emit("importing", true);
        await nextTick();
        expect(isBackDisabled()).toBe(true);

        builder.vm.$emit("importing", false);
        await nextTick();
        expect(isBackDisabled()).toBe(false);
    });
});
