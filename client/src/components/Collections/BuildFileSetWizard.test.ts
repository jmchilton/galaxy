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

    it("can't go back or take another workbook while the rule builder imports, as the rules would be lost", async () => {
        const wrapper = mount(BuildFileSetWizard as object, {
            props: { fileSourcesConfigured: false, mode: "standalone" },
            global: {
                ...getLocalVue(),
                stubs: { RuleCollectionBuilder: { name: "RuleCollectionBuilder", template: "<div />" } },
            },
        });
        const clickNext = () => wrapper.get(".go-next-btn").trigger("click");
        await clickNext();
        await wrapper.get('[data-import-source-from="pasted_table"]').trigger("click");
        await clickNext();
        await wrapper.get(".paste-data textarea").setValue("https://example.org/1.txt");
        await clickNext();
        const builder = wrapper.getComponent({ name: "RuleCollectionBuilder" });
        const isBackDisabled = () => wrapper.get<HTMLButtonElement>(".go-back-btn").element.disabled;
        const takesWorkbook = () => wrapper.find("svg.workbook-upload-helper").exists();

        builder.vm.$emit("importing", true);
        await nextTick();
        expect(isBackDisabled()).toBe(true);
        expect(takesWorkbook()).toBe(false);

        builder.vm.$emit("importing", false);
        await nextTick();
        expect(isBackDisabled()).toBe(false);
        expect(takesWorkbook()).toBe(true);
    });
});
