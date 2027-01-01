import { createTestingPinia } from "@pinia/testing";
import { shallowMount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { getLocalVue } from "tests/jest/helpers";

import { useServerMock } from "@/api/client/__mocks__";

import GButton from "./BaseComponents/GButton.vue";
import RuleComponent from "./RuleBuilder/RuleComponent.vue";
import RuleDisplay from "./RuleBuilder/RuleDisplay.vue";
import RuleGrid from "./RuleBuilder/RuleGrid.vue";
import RuleTargetComponent from "./RuleBuilder/RuleTargetComponent.vue";
import RuleCollectionBuilder from "./RuleCollectionBuilder.vue";

const { server, http } = useServerMock();

const LIST = {
    collection_type: "list",
    elements: [{ element_identifier: "sample1", object: { id: "1", tags: ["group:treated"] } }],
};

async function mountBuilder(elementsType, initialElements) {
    const wrapper = shallowMount(RuleCollectionBuilder, {
        localVue: getLocalVue(),
        pinia: createTestingPinia({ createSpy: jest.fn }),
        propsData: { elementsType, initialElements, importType: "datasets" },
        stubs: { GButton, RuleComponent, RuleDisplay, RuleTargetComponent },
    });
    await flushPromises();
    return wrapper;
}

async function removeAllRules(wrapper) {
    while (wrapper.find(".rules .fa-times").exists()) {
        await wrapper.find(".rules .fa-times").trigger("click");
    }
}

async function openMetadataMenu(wrapper) {
    await wrapper.find(".rule-link-add-column-metadata").trigger("click");
    return wrapper.findAll(".rule-edit-add-column-metadata option").wrappers;
}

describe("RuleCollectionBuilder metadata menu", () => {
    beforeEach(() => {
        server.use(
            http.get("/api/datatypes", ({ response }) => response(200).json([])),
            http.get("/api/genomes", ({ response }) => response(200).json([])),
        );
    });

    it.each([
        ["remote_files", [{ uri: "gxfiles://test/a.txt" }], { URL: "gxfiles://test/a.txt" }],
        ["ftp", [{ path: "a.txt" }], { Path: "a.txt" }],
        ["datasets", [{ id: "1", hid: 4, name: "a.txt" }], { "History ID (hid)": 4, Name: "a.txt" }],
        ["library_datasets", [{ id: "1", name: "a.txt" }], { Name: "a.txt" }],
        ["collection_contents", LIST, { "List Identifier": "sample1", "List Index": "0", Tags: "group:treated" }],
    ])("adds a column for every entry (%s)", async (elementsType, elements, cellsByLabel) => {
        const wrapper = await mountBuilder(elementsType, elements);
        await removeAllRules(wrapper);

        const labels = Object.keys(cellsByLabel);
        for (const index of labels.keys()) {
            const options = await openMetadataMenu(wrapper);
            expect(options.map((option) => option.text())).toEqual(labels);
            await options[index].setSelected();
            await wrapper.find(".rule-editor-ok").trigger("click");
        }
        expect(wrapper.find(".rule-error").exists()).toBe(false);
        expect(wrapper.findComponent(RuleGrid).props("data")).toEqual([Object.values(cellsByLabel)]);
    });

    it("can import remote files again after a reset", async () => {
        const wrapper = await mountBuilder("remote_files", [{ uri: "gxfiles://test/a.txt" }]);
        const importButton = () => wrapper.findAllComponents(GButton).wrappers.find((b) => b.classes("rule-btn-okay"));

        await wrapper.find(".rule-btn-reset").trigger("click");
        expect(importButton().props("disabled")).toBe(true);

        const [url] = await openMetadataMenu(wrapper);
        await url.setSelected();
        await wrapper.find(".rule-editor-ok").trigger("click");
        await wrapper.find(".rule-link-mapping").trigger("click");
        await wrapper.find(".rule-add-mapping-url").trigger("click");
        expect(importButton().props("disabled")).toBe(false);
    });
});
