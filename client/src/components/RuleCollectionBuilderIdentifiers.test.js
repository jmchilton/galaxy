import { createTestingPinia } from "@pinia/testing";
import { shallowMount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { getLocalVue } from "tests/jest/helpers";

import { useServerMock } from "@/api/client/__mocks__";

import GButton from "./BaseComponents/GButton.vue";
import RuleComponent from "./RuleBuilder/RuleComponent.vue";
import RuleDisplay from "./RuleBuilder/RuleDisplay.vue";
import RuleCollectionBuilder from "./RuleCollectionBuilder.vue";

const { server, http } = useServerMock();

const LIST_MAPPING = [
    { type: "url", columns: [0] },
    { type: "list_identifiers", columns: [1] },
];

function link(name) {
    return `https://example.org/${name}.txt`;
}

async function mountBuilder(propsData) {
    const wrapper = shallowMount(RuleCollectionBuilder, {
        localVue: getLocalVue(),
        pinia: createTestingPinia({ createSpy: jest.fn }),
        propsData: { elementsType: "raw", gridImplementation: "ag", ...propsData },
        // Rules are edited in these two.
        stubs: { RuleComponent, RuleDisplay },
    });
    await wrapper.setData({ collectionName: "samples" });
    await flushPromises();
    return wrapper;
}

function messages(wrapper) {
    return wrapper.findAll(".alert-area li").wrappers.map((message) => message.text());
}

function createButton(wrapper) {
    return wrapper.findAllComponents(GButton).wrappers.find((button) => button.classes("create-collection"));
}

function isCreateEnabled(wrapper) {
    return !createButton(wrapper).props("disabled");
}

describe("RuleCollectionBuilder validation", () => {
    beforeEach(() => {
        server.use(
            http.get("/api/datatypes", ({ response }) => response(200).json([])),
            http.get("/api/genomes", ({ response }) => response(200).json([])),
        );
    });

    it("only reports the rule if a rule failed", async () => {
        const wrapper = await mountBuilder({
            initialElements: [[link("s1"), "treated"]],
            initialRules: {
                rules: [{ type: "add_column_regex", target_column: 1, expression: "control" }],
                mapping: [
                    { type: "url", columns: [0] },
                    { type: "list_identifiers", columns: [2] },
                ],
            },
        });

        expect(messages(wrapper)).toEqual(["There is an error with one of your rules."]);
        expect(isCreateEnabled(wrapper)).toBe(false);
    });

    it("accepts a corrected rule", async () => {
        const wrapper = await mountBuilder({
            initialElements: [[link("s1"), "treated"]],
            initialRules: {
                // Older saved rules have no allow_unmatched.
                rules: [{ type: "add_column_regex", target_column: 1, expression: "control" }],
                mapping: LIST_MAPPING,
            },
        });
        expect(isCreateEnabled(wrapper)).toBe(false);

        await wrapper.find(".rules .fa-edit").trigger("click");
        await wrapper.find(".rule-edit-add-column-regex input[type='checkbox']").setChecked();
        await wrapper.find(".rule-editor-ok").trigger("click");

        expect(messages(wrapper)).toEqual([]);
        expect(isCreateEnabled(wrapper)).toBe(true);
    });

    it("explains on Create that a mapped column doesn't exist", async () => {
        const wrapper = await mountBuilder({ initialElements: [[link("s1")]], initialMapping: LIST_MAPPING });
        expect(isCreateEnabled(wrapper)).toBe(true);

        await createButton(wrapper).vm.$emit("click");

        expect(wrapper.text()).toContain("You have undefined columns in your rules.");
    });

    it("saves rules of the Apply Rules tool that leave identifiers empty", async () => {
        const saveRulesFn = jest.fn();
        const wrapper = await mountBuilder({
            elementsType: "collection_contents",
            initialElements: {
                collection_type: "list",
                elements: [{ element_identifier: "one", object: { tags: [] } }],
            },
            initialRules: {
                rules: [{ type: "add_column_group_tag_value", value: "condition", default_value: "" }],
                mapping: [{ type: "list_identifiers", columns: [0] }],
            },
            saveRulesFn,
        });
        expect(messages(wrapper)).toEqual([]);
        expect(isCreateEnabled(wrapper)).toBe(true);

        await createButton(wrapper).vm.$emit("click");

        expect(saveRulesFn).toHaveBeenCalledWith({
            rules: [{ type: "add_column_group_tag_value", value: "condition", default_value: "" }],
            mapping: [{ type: "list_identifiers", columns: [0] }],
        });
    });
});
