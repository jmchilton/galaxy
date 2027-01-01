import { createTestingPinia } from "@pinia/testing";
import { shallowMount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { getLocalVue } from "tests/jest/helpers";

import { useServerMock } from "@/api/client/__mocks__";

import GButton from "./BaseComponents/GButton.vue";
import RuleComponent from "./RuleBuilder/RuleComponent.vue";
import RuleDisplay from "./RuleBuilder/RuleDisplay.vue";
import RuleGrid from "./RuleBuilder/RuleGrid.vue";
import RuleCollectionBuilder from "./RuleCollectionBuilder.vue";

const { server, http } = useServerMock();

const LIST_MAPPING = [
    { type: "url", columns: [0] },
    { type: "list_identifiers", columns: [1] },
];

const NESTED_PAIRS_MAPPING = [
    { type: "url", columns: [0] },
    { type: "list_identifiers", columns: [1, 2] },
    { type: "paired_identifier", columns: [3] },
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

    it("names the rows without an identifier and doesn't import them", async () => {
        const wrapper = await mountBuilder({
            initialElements: [
                [link("s1"), "treated", "s1", "1"],
                [link("s2"), "", "s2", "1"],
                [link("s3"), "control", "  ", "1"],
                [link("s4"), "control", "s4"],
            ],
            initialMapping: NESTED_PAIRS_MAPPING,
        });

        expect(messages(wrapper)).toEqual([
            expect.stringContaining(`Column B has no identifier in row 2 (${link("s2")}).`),
            expect.stringContaining(`Column C has no identifier in row 3 (${link("s3")}).`),
            expect.stringContaining(`Column D has no identifier in row 4 (${link("s4")}).`),
        ]);
        expect(isCreateEnabled(wrapper)).toBe(false);
    });

    it("also names them if datasets were chosen but list identifiers are mapped", async () => {
        const wrapper = await mountBuilder({
            importType: "datasets",
            initialElements: [[link("s1"), ""]],
            initialMapping: LIST_MAPPING,
        });

        expect(messages(wrapper)).toEqual([expect.stringContaining("Column B has no identifiers.")]);
    });

    it("tells a wizard at once that it can't import", async () => {
        const wrapper = await mountBuilder({ initialElements: [[link("s1"), ""]], initialMapping: LIST_MAPPING });

        expect(wrapper.emitted("validInput")).toEqual([[false]]);
    });

    it("names the rows without a collection name or a link", async () => {
        const wrapper = await mountBuilder({
            initialElements: [
                [link("s1"), "s1", "treated"],
                [link("s2"), "s2", ""],
                ["", "s3", "control"],
            ],
            initialMapping: [...LIST_MAPPING, { type: "collection_name", columns: [2] }],
        });

        expect(messages(wrapper)).toEqual([
            expect.stringContaining(`Column C has no collection name in row 2 (${link("s2")}).`),
            expect.stringContaining("Column A has no link in row 3 (s3)."),
        ]);
    });

    it("names the rows without an FTP path when importing separate datasets", async () => {
        const wrapper = await mountBuilder({
            importType: "datasets",
            initialElements: [
                ["one.txt", "one"],
                [" ", "two"],
            ],
            initialMapping: [
                { type: "ftp_path", columns: [0] },
                { type: "name", columns: [1] },
            ],
        });

        expect(messages(wrapper)).toEqual([expect.stringContaining("Column A has no path in row 2 (two).")]);
    });

    it.each(["paired_identifier", "paired_or_unpaired_identifier"])(
        "warns that filtering out half of a pair leaves an incomplete pair (%s)",
        async (pairMapping) => {
            const wrapper = await mountBuilder({
                initialElements: [
                    [link("s1"), "s1", "1"],
                    ["", "s1", "2"],
                ],
                initialMapping: [...LIST_MAPPING, { type: pairMapping, columns: [2] }],
            });

            expect(messages(wrapper)).toEqual([
                expect.stringMatching(/^Column A has no link in row 2 \(s1, 2\)\..* incomplete pairs\.$/),
            ]);
        },
    );

    it("filters out identifiers that are only spaces", async () => {
        const wrapper = await mountBuilder({
            initialElements: [
                [link("s1"), "s1"],
                [link("s2"), " "],
            ],
            initialRules: {
                rules: [{ type: "add_filter_empty", target_column: 1, invert: false }],
                mapping: LIST_MAPPING,
            },
        });

        expect(wrapper.findComponent(RuleGrid).props("data")).toEqual([[link("s1"), "s1"]]);
        expect(messages(wrapper)).toEqual([]);
    });

    it("adds the columns of rules in the same place to short rows", async () => {
        const wrapper = await mountBuilder({
            initialElements: [[link("s1"), "s1"], [link("s2")]],
            initialRules: { rules: [{ type: "add_column_rownum", start: 1 }], mapping: LIST_MAPPING },
        });

        expect(wrapper.findComponent(RuleGrid).props("data")).toEqual([
            [link("s1"), "s1", "1"],
            [link("s2"), "", "2"],
        ]);
    });

    it("names existing datasets", async () => {
        const wrapper = await mountBuilder({
            elementsType: "datasets",
            initialElements: [
                { hid: 1, name: "one.txt" },
                { hid: 2, name: "two.txt" },
            ],
            initialRules: {
                rules: [
                    { type: "add_column_metadata", value: "name" },
                    { type: "add_column_regex", target_column: 0, expression: "one", allow_unmatched: true },
                ],
                mapping: [{ type: "list_identifiers", columns: [1] }],
            },
        });

        expect(messages(wrapper)).toEqual([expect.stringContaining("row 2 (two.txt).")]);
    });

    it("only reports the rule if a rule failed", async () => {
        const wrapper = await mountBuilder({
            initialElements: [[link("s1"), "treated"]],
            initialRules: {
                rules: [
                    { type: "add_column_regex", target_column: 1, expression: "control" },
                    { type: "add_column_rownum", start: 1 },
                ],
                mapping: [
                    { type: "url", columns: [0] },
                    { type: "list_identifiers", columns: [2] },
                ],
            },
        });

        expect(messages(wrapper)).toEqual(["There is an error with one of your rules."]);
        expect(isCreateEnabled(wrapper)).toBe(false);
        const rules = wrapper.findAllComponents(RuleDisplay);
        expect(rules.at(0).find(".rule-error").exists()).toBe(true);
        expect(rules.at(1).find(".rule-warning").exists()).toBe(true);
    });

    it("disables the button if a rule is removed that another one needs", async () => {
        const wrapper = await mountBuilder({
            initialElements: [[link("s1"), "s1"]],
            initialRules: {
                rules: [
                    { type: "add_column_rownum", start: 1 },
                    { type: "add_filter_empty", target_column: 2, invert: false },
                ],
                mapping: LIST_MAPPING,
            },
        });
        expect(isCreateEnabled(wrapper)).toBe(true);

        await wrapper.find(".rules .fa-times").trigger("click");

        expect(wrapper.findAllComponents(RuleDisplay)).toHaveLength(1);
        expect(wrapper.find(".rule-error").text()).toContain("This rule uses a column that doesn't exist.");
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

    it("only reports a mapped column that doesn't exist, not its rows", async () => {
        const wrapper = await mountBuilder({ initialElements: [[link("s1")]], initialMapping: LIST_MAPPING });

        expect(messages(wrapper)).toEqual(["You have undefined columns in your rules."]);
        expect(isCreateEnabled(wrapper)).toBe(false);
    });

    it("accepts existing datasets if their rules have an empty link column", async () => {
        const wrapper = await mountBuilder({
            elementsType: "datasets",
            initialElements: [{ hid: 1, name: "one.txt" }],
            // Saved rules of an import by link can be used again here.
            initialRules: {
                rules: [
                    { type: "add_column_value", value: "" },
                    { type: "add_column_metadata", value: "name" },
                ],
                mapping: LIST_MAPPING,
            },
        });

        expect(messages(wrapper)).toEqual([]);
        expect(isCreateEnabled(wrapper)).toBe(true);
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
