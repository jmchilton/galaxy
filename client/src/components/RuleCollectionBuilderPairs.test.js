import { createTestingPinia } from "@pinia/testing";
import { shallowMount } from "@vue/test-utils";
import { fetch } from "api/tools";
import flushPromises from "flush-promises";
import { getLocalVue } from "tests/jest/helpers";

import { useServerMock } from "@/api/client/__mocks__";

import GButton from "./BaseComponents/GButton.vue";
import RuleCollectionBuilder from "./RuleCollectionBuilder.vue";

jest.mock("api/tools", () => ({
    // The answer doesn't matter here. Without one the builder just waits.
    fetch: jest.fn(() => new Promise(() => {})),
}));
jest.mock("app", () => ({
    getGalaxyInstance: () => ({ currHistoryPanel: { model: { id: "history" } } }),
}));

const { server, http } = useServerMock();

function link(row) {
    return `https://example.org/${row.join("_")}.txt`;
}

async function mountBuilder(propsData) {
    const wrapper = shallowMount(RuleCollectionBuilder, {
        localVue: getLocalVue(),
        pinia: createTestingPinia({ createSpy: jest.fn }),
        propsData: { elementsType: "raw", gridImplementation: "ag", ...propsData },
        stubs: { StateDiv: false },
    });
    await wrapper.setData({ collectionName: "samples" });
    await flushPromises();
    return wrapper;
}

/** Each row has its list identifiers, and the indicator of its place in the pair last. */
function mountWithLinks(rows, { pairMapping = "paired_or_unpaired_identifier" } = {}) {
    const listColumns = rows[0].slice(0, -1).map((_, index) => index + 1);
    const initialMapping = [
        { type: "url", columns: [0] },
        { type: pairMapping, columns: [rows[0].length] },
    ];
    if (listColumns.length > 0) {
        initialMapping.push({ type: "list_identifiers", columns: listColumns });
    }
    return mountBuilder({ initialElements: rows.map((row) => [link(row), ...row]), initialMapping });
}

function createButton(wrapper) {
    return wrapper.findAllComponents(GButton).wrappers.find((button) => button.classes("create-collection"));
}

function messages(wrapper) {
    return wrapper.findAll(".alert-area li").wrappers.map((message) => message.text());
}

function nestedNames(elements) {
    return Object.fromEntries(
        elements.map(({ name, ...element }) => {
            const children = element.elements ?? element.element_identifiers;
            return [name, children ? nestedNames(children) : (element.url ?? element.id)];
        }),
    );
}

/** Press the button and return the type and the nested names of the collection that Galaxy is asked for. */
async function create(wrapper) {
    createButton(wrapper).vm.$emit("click");
    await flushPromises();
    if (fetch.mock.calls.length > 0) {
        const [target] = fetch.mock.calls[0][0].targets;
        return [target.collection_type, nestedNames(target.elements)];
    }
    const [request] = wrapper.emitted("onAttemptCreate")?.[0][0] ?? [];
    return request && [request.collectionType, nestedNames(request.elementIdentifiers)];
}

describe("RuleCollectionBuilder pairs", () => {
    beforeEach(() => {
        fetch.mockClear();
        server.use(
            http.get("/api/datatypes", ({ response }) => response(200).json([])),
            http.get("/api/genomes", ({ response }) => response(200).json([])),
        );
    });

    it("creates pairs from all ways to write the indicators", async () => {
        const wrapper = await mountWithLinks(
            [
                ["a", "1"],
                ["a", "2"],
                ["b", "F"],
                ["b", "r"],
                ["c", "R2"],
                ["c", "R1"],
                ["d", "Forward"],
                ["d", "reverse"],
                ["only reverse", "2"],
            ],
            { pairMapping: "paired_identifier" },
        );

        expect(await create(wrapper)).toEqual([
            "list:paired",
            {
                a: { forward: link(["a", "1"]), reverse: link(["a", "2"]) },
                b: { forward: link(["b", "F"]), reverse: link(["b", "r"]) },
                c: { forward: link(["c", "R1"]), reverse: link(["c", "R2"]) },
                d: { forward: link(["d", "Forward"]), reverse: link(["d", "reverse"]) },
                "only reverse": { reverse: link(["only reverse", "2"]) },
            },
        ]);
    });

    it("creates pairs from history datasets in nested lists", async () => {
        const names = ["treated_a_1", "treated_a_2", "control_a_1", "control_a_2", "control_b_u"];
        const wrapper = await mountBuilder({
            elementsType: "datasets",
            initialElements: names.map((name) => ({ id: name, name })),
            initialRules: {
                rules: [
                    { type: "add_column_metadata", value: "name" },
                    { type: "add_column_regex", target_column: 0, expression: "(.*)_(.*)_(.*)", group_count: 3 },
                ],
                mapping: [
                    { type: "list_identifiers", columns: [1, 2] },
                    { type: "paired_or_unpaired_identifier", columns: [3] },
                ],
            },
        });

        expect(await create(wrapper)).toEqual([
            "list:list:paired_or_unpaired",
            {
                treated: { a: { forward: "treated_a_1", reverse: "treated_a_2" } },
                control: { a: { forward: "control_a_1", reverse: "control_a_2" }, b: { unpaired: "control_b_u" } },
            },
        ]);
    });

    it("nests the rows of several collections", async () => {
        const rows = [
            ["second", "treated", "a"],
            ["first", "treated", "a"],
            ["second", "control", "a"],
            ["second", "treated", "b"],
        ];
        const wrapper = await mountBuilder({
            initialElements: rows.map((row) => [link(row), ...row]),
            initialMapping: [
                { type: "url", columns: [0] },
                { type: "collection_name", columns: [1] },
                { type: "list_identifiers", columns: [2, 3] },
            ],
        });
        await create(wrapper);

        const { targets } = fetch.mock.calls[0][0];
        expect(targets.map(({ name, elements }) => [name, nestedNames(elements)])).toEqual([
            ["second", { treated: { a: link(rows[0]), b: link(rows[3]) }, control: { a: link(rows[2]) } }],
            ["first", { treated: { a: link(rows[1]) } }],
        ]);
        expect(targets[0].elements.map((element) => element.collection_type)).toEqual(["list", "list"]);
    });

    it("only asks for an identifier while none is chosen", async () => {
        const wrapper = await mountBuilder({
            initialElements: [[link(["a"])], [link(["b"])]],
            initialMapping: [{ type: "url", columns: [0] }],
        });

        expect(messages(wrapper)).toEqual(["Specify a column as a list identifier."]);
    });

    it("doesn't check the pairs of Apply Rules, which the server makes", async () => {
        const wrapper = await mountBuilder({
            elementsType: "collection_contents",
            initialElements: { collection_type: "list", elements: [{ element_identifier: "2", object: {} }] },
            initialRules: {
                rules: [{ type: "add_column_metadata", value: "identifier0" }],
                mapping: [{ type: "paired_or_unpaired_identifier", columns: [0] }],
            },
        });

        expect(messages(wrapper)).toEqual([]);
        expect(createButton(wrapper).props("disabled")).toBe(false);
    });

    it("refuses two files with the same place in a pair", async () => {
        const wrapper = await mountWithLinks([
            ["a", "1"],
            ["a", "F"],
        ]);

        expect(messages(wrapper)).toEqual([expect.stringContaining("the same pair indicator for a.")]);
        expect(createButton(wrapper).props("disabled")).toBe(true);
    });

    it("refuses files with the same identifier in an inner list", async () => {
        const rows = [
            ["treated", "a"],
            ["treated", "a"],
            ["control", "a"],
        ];
        const wrapper = await mountBuilder({
            initialElements: rows.map((row) => [link(row), ...row]),
            initialMapping: [
                { type: "url", columns: [0] },
                { type: "list_identifiers", columns: [1, 2] },
            ],
        });

        expect(messages(wrapper)).toEqual([expect.stringContaining("with the identifier treated / a.")]);
        expect(createButton(wrapper).props("disabled")).toBe(true);
    });

    it("doesn't create anything while a rule fails", async () => {
        const wrapper = await mountBuilder({
            initialElements: [[link(["a"]), "a"]],
            initialRules: {
                rules: [{ type: "add_filter_regex", target_column: 0, expression: "(a", invert: false }],
                mapping: [
                    { type: "url", columns: [0] },
                    { type: "list_identifiers", columns: [1] },
                ],
            },
        });

        expect(messages(wrapper)).toEqual(["There is an error with one of your rules."]);
        expect(createButton(wrapper).props("disabled")).toBe(true);
    });

    it.each([
        ["paired_identifier", "u", "F, R, 1, 2, R1, R2, forward, reverse"],
        ["paired_or_unpaired_identifier", "x", "F, R, 1, 2, R1, R2, forward, reverse, unpaired, u"],
    ])("refuses an unknown indicator (%s)", async (pairMapping, indicator, allowed) => {
        const wrapper = await mountWithLinks([["a", indicator]], { pairMapping });

        expect(messages(wrapper)).toEqual([
            `There is an unknown pair indicator: a / "${indicator}". Use one of ${allowed}.`,
        ]);
        expect(createButton(wrapper).props("disabled")).toBe(true);
    });

    it("looks for the partner of a forward file in the same inner list", async () => {
        const wrapper = await mountWithLinks([
            ["treated", "a", "2"],
            ["treated", "a", "1"],
            ["control", "a", "1"],
        ]);

        expect(await create(wrapper)).toEqual([
            "list:list:paired_or_unpaired",
            {
                treated: { a: { forward: link(["treated", "a", "1"]), reverse: link(["treated", "a", "2"]) } },
                control: { a: { unpaired: link(["control", "a", "1"]) } },
            },
        ]);
    });

    it("makes a single file unpaired without a list around it", async () => {
        const wrapper = await mountWithLinks([["1"]]);

        expect(await create(wrapper)).toEqual(["paired_or_unpaired", { unpaired: link(["1"]) }]);
    });

    it("names samples whose files don't fit together, and doesn't create them", async () => {
        const wrapper = await mountWithLinks([
            ["a", "1"],
            ["a", "2"],
            ["only reverse", "2"],
            ["mixed", "1"],
            ["mixed", "u"],
            ["also mixed", "2"],
            ["also mixed", "u"],
        ]);

        expect(messages(wrapper)).toEqual([
            expect.stringContaining("no forward file for only reverse."),
            expect.stringContaining("for mixed, also mixed."),
        ]);
        expect(createButton(wrapper).props("disabled")).toBe(true);
        expect(wrapper.emitted("validInput")).toEqual([[false]]);
    });

    it("names only some of many samples", async () => {
        const wrapper = await mountWithLinks(["a", "b", "c", "d", "e", "f", "g"].map((sample) => [sample, "2"]));

        expect(messages(wrapper)).toEqual([expect.stringContaining("for a, b, c, d, e and 2 more.")]);
    });
});
