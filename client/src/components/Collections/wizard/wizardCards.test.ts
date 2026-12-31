import { getLocalVue } from "@tests/vitest/helpers";
import { mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";

import CreatingWhat from "./CreatingWhat.vue";
import SelectDataset from "./SelectDataset.vue";
import SourceFromCollectionApplyRules from "./SourceFromCollectionApplyRules.vue";
import SourceFromRemoteFiles from "./SourceFromRemoteFiles.vue";

const { dataDialog } = vi.hoisted(() => ({ dataDialog: vi.fn() }));
vi.mock("@/app", () => ({ getGalaxyInstance: () => ({ data: { dialog: dataDialog } }) }));

const localVue = getLocalVue();

function mountCard(component: object, propsData = {}) {
    return mount(component, { propsData, localVue });
}

// The browser tests pick the other cards.
describe("wizard cards", () => {
    it("marks what is being created", () => {
        const wrapper = mountCard(CreatingWhat, { creatingWhat: "collections" });
        expect(wrapper.get("[data-creating-what='collections']").classes()).toContain("border-primary");
        expect(wrapper.get("[data-creating-what='datasets']").classes()).not.toContain("border-primary");
    });

    it.each([
        ["remote_files", SourceFromRemoteFiles],
        ["collection", SourceFromCollectionApplyRules],
    ])("picks %s as the source of a rule-based import", async (source, component) => {
        const wrapper = mountCard(component, { selected: false });
        await wrapper.get(`[data-import-source-from='${source}']`).trigger("click");
        expect(wrapper.emitted("select")).toEqual([[source]]);
    });

    it("opens the dataset dialog at once and again when its card is picked", async () => {
        dataDialog.mockClear();
        const wrapper = mountCard(SelectDataset);
        expect(dataDialog).toHaveBeenCalledTimes(1);
        await wrapper.get(".wizard-selection-card").trigger("click");
        expect(dataDialog).toHaveBeenCalledTimes(2);
    });

    it("doesn't present a card that only opens a dialog as a toggle", () => {
        const button = mountCard(SelectDataset).get(".wizard-selection-card.border-primary button");
        expect(button.attributes("aria-pressed")).toBeUndefined();
    });
});
