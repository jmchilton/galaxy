import "@/composables/__mocks__/filter";

import { createTestingPinia } from "@pinia/testing";
import { dispatchEvent, getLocalVue, injectTestRouter } from "@tests/vitest/helpers";
import { mount, type Wrapper } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AnyHistory } from "@/api";
import { HttpResponse, useServerMock } from "@/api/client/__mocks__";
import { setMockConfig } from "@/composables/__mocks__/config";
import { type EventData, useEventStore } from "@/stores/eventStore";
import { useFileSourcesStore } from "@/stores/fileSourcesStore";
import { useHistoryItemsStore } from "@/stores/historyItemsStore";
import { useHistoryStore } from "@/stores/historyStore";

import WorkflowRun from "./WorkflowRun.vue";
import WorkflowRunFormSimple from "./WorkflowRunFormSimple.vue";
import FormData from "@/components/Form/Elements/FormData/FormData.vue";

vi.mock("@/composables/config");
vi.mock("@/composables/filter");
vi.mock("@/components/Form/Elements/FormData/FormDataWorkflowRunTabs.vue", () => ({
    default: { render: () => null },
}));
setMockConfig({});

const { server, http } = useServerMock();

/** The server offers the newest items first, and only so many of them. */
const PAGE_SIZE = 3;

interface Item {
    hid: number;
    type: "dataset" | "dataset_collection";
    deleted?: boolean;
    visible?: boolean;
    collection_type?: string;
}

type InputDefinition = Record<string, unknown>;

interface Invocation {
    inputs: Record<string, { values?: Array<{ id: string }> } | null>;
    replacement_dict: Record<string, string>;
}

/** Histories as the requests of the run form see them */
class FakeHistories {
    histories: Record<string, Item[]> = { first: [], other: [] };
    current = "first";
    stepLabel: string | null = "reads";
    replacementParameters: string[] = [];
    invocations: Invocation[] = [];
    lookups = 0;
    /** Called once */
    beforeNextLookupAnswer?: () => void | Promise<void>;
    lookupsFail = false;

    add(...items: Array<Partial<Item> & { hid: number }>) {
        this.histories[this.current]!.push(...items.map((item) => ({ type: "dataset" as const, ...item })));
    }

    update(hid: number, changes: Partial<Item>) {
        Object.assign(this.histories[this.current]!.find((item) => item.hid === hid)!, changes);
    }

    summary(item: Item, historyId: string) {
        return {
            id: `${historyId}-${item.hid}`,
            hid: item.hid,
            name: `item ${item.hid}`,
            history_content_type: item.type,
            extension: "txt",
            state: "ok",
            deleted: item.deleted ?? false,
            visible: item.visible ?? true,
            collection_type: item.collection_type,
            populated_state: "ok",
            elements_states: { ok: 1 },
            elements_datatypes: ["txt"],
            tags: [],
        };
    }

    /** What the inputs offer, newest first */
    listOptions(historyId: string, isCollection: boolean) {
        return this.histories[historyId]!.filter(
            (item) =>
                (item.type === "dataset_collection") === isCollection &&
                !item.deleted &&
                item.visible !== false &&
                (!isCollection || item.collection_type === "list"),
        )
            .sort((a, b) => b.hid - a.hid)
            .map((item) => this.summary(item, historyId));
    }

    inputStep(input: InputDefinition, index: number) {
        const step = {
            step_index: index,
            step_label: this.stepLabel && `${this.stepLabel}${index || ""}`,
            replacement_parameters: this.replacementParameters,
        };
        if (input.type === "text") {
            const inputs = [{ name: "input", value: "", ...input }];
            return { ...step, step_type: "parameter_input", step_name: "Parameter", inputs };
        }
        const isCollection = input.type === "data_collection";
        const src = isCollection ? "hdca" : "hda";
        const options = this.listOptions(this.current, isCollection).slice(0, PAGE_SIZE);
        // The server fills in a collection without comparing its type, and nothing if the input is optional.
        const newest = isCollection
            ? this.histories[this.current]!.filter((item) => item.type === "dataset_collection").at(-1)
            : options[0];
        const initial = input.optional ? undefined : newest;
        return {
            ...step,
            step_type: isCollection ? "data_collection_input" : "data_input",
            step_name: "Input",
            output_connections: [],
            inputs: [
                {
                    name: "input",
                    type: "data",
                    optional: false,
                    multiple: false,
                    acceptable_extensions: ["txt"],
                    options: {
                        [src]: options.map(({ id, hid, name }) => {
                            return { id, hid, name, src, tags: [], keep: false, batch: false };
                        }),
                    },
                    value: initial ? { values: [{ id: `${this.current}-${initial.hid}`, src }] } : null,
                    ...input,
                },
            ],
        };
    }

    runData(inputs: InputDefinition[]) {
        return {
            id: "workflow",
            workflow_id: "workflow",
            name: "workflow",
            owner: "user",
            version: 0,
            history_id: this.current,
            has_upgrade_messages: false,
            steps: inputs.map((input, index) => this.inputStep(input, index)),
        };
    }

    handlers(inputs: InputDefinition[]) {
        return [
            http.untyped.get("/api/workflows/:id/download", () => HttpResponse.json(this.runData(inputs))),
            http.untyped.post("/api/workflows/:id/invocations", async ({ request }) => {
                this.invocations.push((await request.json()) as Invocation);
                // Without an invocation in the answer, the form stays open.
                return HttpResponse.json([]);
            }),
            http.untyped.get("/api/histories/:id/contents", async ({ request, params }) => {
                const query = new URL(request.url).searchParams;
                const historyId = params.id as string;
                if (query.get("q") !== "type_id-in") {
                    const offset = Number(query.get("offset"));
                    return HttpResponse.json(this.listOptions(historyId, false).slice(offset, offset + PAGE_SIZE));
                }
                this.lookups++;
                const typeIds = query.get("qv")!.split(",");
                const items = this.histories[historyId]!.filter((item) =>
                    typeIds.includes(`${item.type}-${historyId}-${item.hid}`),
                ).map((item) => this.summary(item, historyId));
                const beforeAnswer = this.beforeNextLookupAnswer;
                this.beforeNextLookupAnswer = undefined;
                await beforeAnswer?.();
                return this.lookupsFail ? HttpResponse.json({}, { status: 500 }) : HttpResponse.json(items);
            }),
        ];
    }
}

const NOT_IN_HISTORY = "The chosen dataset isn't in this history. Please choose again.";

const COLLECTION_INPUT = { type: "data_collection", collection_types: ["list"] };

describe("choices in the workflow run forms", () => {
    let histories: FakeHistories;
    let wrapper: Wrapper<any>;

    beforeEach(() => {
        histories = new FakeHistories();
        histories.histories.other!.push({ hid: 8, type: "dataset" });
    });

    async function settle() {
        // A lookup takes more than one round of requests.
        for (let i = 0; i < 4; i++) {
            await flushPromises();
            await new Promise((resolve) => setTimeout(resolve, 5));
        }
    }

    function setCurrentHistory(historyId: string) {
        // The current history is private to the store, and defaults to the first one.
        const history = { id: historyId, name: historyId, user_id: "user" } as AnyHistory;
        useHistoryStore().$patch((state) => (state.storedHistories = { [historyId]: history }));
    }

    /** @param input - what differs from a required dataset input, or a list of it for several inputs */
    async function openForm(input: InputDefinition | InputDefinition[] = {}, props: Record<string, unknown> = {}) {
        server.use(...histories.handlers([input].flat()));
        const pinia = createTestingPinia({
            createSpy: vi.fn,
            initialState: {
                userStore: { currentUser: { id: "user", email: "user@galaxy.test", isAnonymous: false } },
                workflowStore: {
                    workflowsByInstanceId: {
                        workflow: { id: "workflow", name: "workflow", owner: "user", version: 0 },
                    },
                },
            },
        });
        setActivePinia(pinia);
        setCurrentHistory("first");
        vi.mocked(useFileSourcesStore().getFileSources).mockResolvedValue([]);
        const localVue = getLocalVue();
        wrapper = mount(WorkflowRun as object, {
            localVue,
            pinia,
            router: injectTestRouter(localVue),
            propsData: { workflowId: "workflow", preferSimpleForm: true, ...props },
            stubs: {
                FontAwesomeIcon: true,
                RouterLink: true,
                WorkflowAnnotation: true,
                OnCompleteActions: true,
            },
        });
        await settle();
    }

    async function reload() {
        const store = useHistoryItemsStore();
        store.$patch({ lastUpdateTime: new Date(store.lastUpdateTime.getTime() + 1000) });
        await settle();
    }

    async function switchHistory(historyId: string) {
        histories.current = historyId;
        setCurrentHistory(historyId);
        await settle();
    }

    function shown() {
        const tags = wrapper.findAll(".multiselect__tag").wrappers;
        const selected = tags.length > 0 ? tags : wrapper.findAll(".multiselect__single").wrappers;
        return selected.map((element) => element.text());
    }

    function offered() {
        return wrapper.findAll(".multiselect__option").wrappers.map((element) => element.text());
    }

    const dataInput = (index = 0) => wrapper.findAllComponents(FormData as any).at(index);

    /** @param index - position among the data inputs */
    async function choose(hid: number, index = 0) {
        const option = dataInput(index)
            .findAll(".multiselect__option")
            .wrappers.find((element) => element.text().startsWith(`${hid}:`));
        await option!.trigger("click");
        await settle();
    }

    const errors = () => wrapper.findAll(".ui-form-error-text").wrappers.map((element) => element.text());

    /** Loads the second page of a dataset input of the simple form, as scrolling to the end of its list does */
    async function loadMore() {
        const page = { name: "0", src: "hda", offset: PAGE_SIZE, limit: PAGE_SIZE };
        dataInput().vm.$emit("load-more", page);
        await settle();
    }

    /** Clicks the run button and returns the items that the workflow was invoked with, if the form lets it run */
    async function run() {
        histories.invocations = [];
        await wrapper.find("#run-workflow").trigger("click");
        await settle();
        const inputs = histories.invocations[0]?.inputs;
        return inputs && Object.values(inputs).flatMap((value) => value?.values?.map(({ id }) => id) ?? []);
    }

    it.each([
        ["reruns", "0", { src: "hda", id: "first-1" }, true],
        ["reruns", "", { src: "hda", id: "first-1" }, true],
        ["opens a landing page", "1", { values: [{ src: "hda", id: "first-1" }] }, false],
    ])(
        "%s with the dataset that is requested as '%s' for an input without a label",
        async (_what, key, value, isRerun) => {
            histories.stepLabel = null;
            histories.add({ hid: 1 }, { hid: 2 });
            await openForm({}, { requestState: { [key]: value }, isRerun });
            expect(shown()).toEqual(["1: item 1"]);
        },
    );

    describe.each([
        ["simple", true],
        ["expanded", false],
    ])("in the %s form", (_name, preferSimpleForm) => {
        it("starts on the newest dataset and keeps it while the input offers it", async () => {
            histories.add({ hid: 1 }, { hid: 2 });
            await openForm({}, { preferSimpleForm });
            expect(shown()).toEqual(["2: item 2"]);
            histories.add({ hid: 3 });
            await reload();
            expect(shown()).toEqual(["2: item 2"]);
        });

        // The browser tests do the same with a chosen dataset.
        it("keeps a chosen and an untouched collection that newer ones push off the first page", async () => {
            const list = { type: "dataset_collection" as const, collection_type: "list" };
            histories.add({ hid: 1, ...list }, { hid: 2, ...list });
            await openForm([COLLECTION_INPUT, COLLECTION_INPUT], { preferSimpleForm });
            await choose(1);
            histories.add({ hid: 3, ...list }, { hid: 4, ...list }, { hid: 5, ...list });
            await reload();
            expect(shown()).toEqual(["1: item 1", "2: item 2"]);
            await reload();
            expect(shown()).toEqual(["1: item 1", "2: item 2"]);
            expect(errors()).toEqual([]);
            expect(await run()).toEqual(["first-1", "first-2"]);
        });

        it("doesn't run with a deleted dataset, says so and lets the user choose again", async () => {
            histories.add({ hid: 1 }, { hid: 2 });
            await openForm({}, { preferSimpleForm });
            await choose(1);
            histories.update(1, { deleted: true });
            await reload();
            expect(shown()).toEqual(["1: item 1"]);
            expect(errors()).toEqual(["Dataset 1 has been deleted. Please choose another one."]);
            expect(await run()).toBeUndefined();
            await choose(2);
            expect(errors()).toEqual([]);
            expect(await run()).toEqual(["first-2"]);
        });

        it("keeps the choice of each input, but doesn't run with it while it is in another history", async () => {
            histories.add({ hid: 1 }, { hid: 2 }, { hid: 3 });
            await openForm([{}, {}, {}], { preferSimpleForm });
            await choose(1, 0);
            await choose(2, 1);
            await switchHistory("other");
            // Nothing was chosen for the third input.
            expect(shown()).toEqual(["8: item 8"]);
            expect(errors()).toEqual([NOT_IN_HISTORY, NOT_IN_HISTORY]);
            await switchHistory("first");
            expect(shown()).toEqual(["1: item 1", "2: item 2", "3: item 3"]);
            expect(errors()).toEqual([]);

            await switchHistory("other");
            await reload();
            expect(shown()).toEqual(["8: item 8"]);
            await choose(8, 0);
            expect(errors()).toEqual([NOT_IN_HISTORY]);
            expect(await run()).toBeUndefined();
            await choose(8, 1);
            expect(errors()).toEqual([]);
            expect(await run()).toEqual(["other-8", "other-8", "other-8"]);
        });

        it("keeps a chosen dataset while the input offers it, also one that arrived after the form was opened", async () => {
            histories.add({ hid: 1 }, { hid: 2 });
            await openForm({}, { preferSimpleForm });
            await choose(1);
            await reload();
            histories.add({ hid: 3 });
            await reload();
            expect(shown()).toEqual(["1: item 1"]);
            await choose(3);
            await reload();
            expect(shown()).toEqual(["3: item 3"]);
            expect(errors()).toEqual([]);
        });

        it("starts on the newest dataset again if the user switches histories without having chosen", async () => {
            histories.add({ hid: 1 }, { hid: 2 });
            await openForm({}, { preferSimpleForm });
            await switchHistory("other");
            expect(shown()).toEqual(["8: item 8"]);
            expect(errors()).toEqual([]);
        });

        it("doesn't keep a collection that only the server's initial value names", async () => {
            histories.add({ hid: 1, type: "dataset_collection", collection_type: "list" });
            histories.add({ hid: 2, type: "dataset_collection", collection_type: "paired" });
            await openForm(COLLECTION_INPUT, { preferSimpleForm });
            expect(shown()).toEqual(["1: item 1"]);
            expect(histories.lookups).toBe(0);
        });
    });

    it("runs without the dataset of an optional input from another history only if the user confirms it", async () => {
        histories.add({ hid: 1 });
        await openForm({ optional: true });
        await choose(1);
        await switchHistory("other");
        expect(errors()).toEqual([NOT_IN_HISTORY]);
        expect(await run()).toBeUndefined();
        await wrapper.find(".multiselect__option").trigger("click");
        await settle();
        expect(shown()).toEqual(["Nothing selected"]);
        expect(errors()).toEqual([]);
        expect(await run()).toEqual([]);
    });

    it("runs again after the chosen dataset was undeleted", async () => {
        histories.add({ hid: 1 }, { hid: 2 });
        await openForm();
        await choose(1);
        histories.update(1, { deleted: true });
        await reload();
        expect(errors()).toEqual(["Dataset 1 has been deleted. Please choose another one."]);
        histories.update(1, { deleted: false });
        await reload();
        expect(errors()).toEqual([]);
        expect(await run()).toEqual(["first-1"]);
    });

    it("refuses a dataset that is requested for a collection input", async () => {
        histories.add({ hid: 1 }, { hid: 2, type: "dataset_collection", collection_type: "list" });
        await openForm(COLLECTION_INPUT, { requestState: { reads: { values: [{ src: "hda", id: "first-1" }] } } });
        expect(shown()).toEqual([]);
        expect(errors()).toEqual(["Dataset 1 doesn't fit this input. Please choose another one."]);
        expect(await run()).toBeUndefined();
    });

    describe("after a switch to the other form", () => {
        const isSimple = () => wrapper.findComponent(WorkflowRunFormSimple).exists();

        async function clickSwitch() {
            const expandLink = ".workflow-expand-form-link";
            if (isSimple() && !wrapper.find(expandLink).exists()) {
                await wrapper.find(".workflow-run-settings").trigger("click");
            }
            const button = isSimple() ? expandLink : "[data-description='use simple workflow form']";
            await wrapper.find(button).trigger("click");
            await settle();
        }

        async function switchForm() {
            const wasSimple = isSimple();
            await clickSwitch();
            expect(isSimple()).toBe(!wasSimple);
        }

        beforeEach(() => {
            histories.add(...[1, 2, 3, 4, 5].map((hid) => ({ hid })));
        });

        it("keeps the values of all inputs, in both directions", async () => {
            histories.replacementParameters = ["name"];
            await openForm([{}, { type: "text" }, { optional: true }]);
            const texts = () => wrapper.findAll(".ui-form-element input.ui-input").wrappers;
            const textValues = () => texts().map((text) => (text.element as HTMLInputElement).value);
            await choose(4);
            await texts()[0]!.setValue("a name");
            await texts()[1]!.setValue("a parameter");
            await switchForm();
            expect(shown()).toEqual(["4: item 4", "Nothing selected"]);
            expect(textValues()).toEqual(["a name", "a parameter"]);
            await choose(3);
            await choose(5, 1);
            await texts()[1]!.setValue("another parameter");
            await texts()[0]!.setValue("another name");
            await switchForm();
            expect(shown()).toEqual(["3: item 3", "5: item 5"]);
            expect(textValues()).toEqual(["another name", "another parameter"]);
            expect(await run()).toEqual(["first-3", "first-5"]);
            expect(histories.invocations[0]!.replacement_dict).toEqual({ name: "another name" });
        });

        it("keeps a dataset that was chosen during the switch, while the form was loaded again", async () => {
            await openForm();
            await loadMore();
            await choose(2);
            // Dataset 2 has to be looked up, as the page that offers it was loaded by the simple form.
            const loadedAgain = new Promise<void>((resolve) => {
                histories.beforeNextLookupAnswer = async () => {
                    histories.add({ hid: 6 });
                    await reload();
                    await loadMore();
                    await choose(1);
                    resolve();
                };
            });
            await clickSwitch();
            expect(isSimple()).toBe(true);
            await loadedAgain;
            await settle();
            expect(isSimple()).toBe(false);
            expect(offered()).toContain("6: item 6");
            expect(shown()).toEqual(["1: item 1"]);
            expect(errors()).toEqual([]);
        });

        it("still knows which dataset was chosen and which one is only the first option", async () => {
            await openForm([{}, {}]);
            await choose(4);
            await switchHistory("other");
            await switchForm();
            expect(shown()).toEqual(["8: item 8"]);
            expect(errors()).toEqual([NOT_IN_HISTORY]);
            await switchHistory("first");
            expect(shown()).toEqual(["4: item 4", "5: item 5"]);
            expect(errors()).toEqual([]);

            await choose(3, 1);
            await switchForm();
            await switchHistory("other");
            expect(shown()).toEqual([]);
            expect(errors()).toEqual([NOT_IN_HISTORY, NOT_IN_HISTORY]);
        });

        it("keeps several datasets unlinked", async () => {
            const ids = ["first-4", "first-5"];
            await openForm({}, { requestState: { reads: { values: ids.map((id) => ({ src: "hda", id })) } } });
            const linkedCheckbox = () => dataInput().find("input[type='checkbox']");
            await linkedCheckbox().setChecked(false);
            await switchForm();
            expect(shown()).toEqual(["4: item 4", "5: item 5"]);
            expect((linkedCheckbox().element as HTMLInputElement).checked).toBe(false);
            expect(await run()).toEqual(ids);
            expect(histories.invocations[0]!.inputs["0"]).toMatchObject({ batch: true, product: true });
        });

        it("keeps an inner collection that was dropped on the input", async () => {
            histories.add({ hid: 6, type: "dataset_collection", collection_type: "list" });
            await openForm(COLLECTION_INPUT);
            const element = {
                id: "element",
                element_identifier: "inner",
                element_type: "dataset_collection",
                object: { id: "child", collection_type: "list" },
            };
            vi.mocked(useEventStore().getDragItems).mockReturnValue([element as EventData]);
            const input = dataInput();
            dispatchEvent(input, "dragenter");
            dispatchEvent(input, "drop");
            await settle();
            await reload();
            expect(shown()).toEqual(["Selected: element"]);
            await switchForm();
            expect(shown()).toEqual(["Collection element (as dataset collection)"]);
            expect(errors()).toEqual([]);
            expect(await run()).toEqual(["element"]);
        });

        it("stays in the form if the dataset can't be looked up", async () => {
            vi.spyOn(console, "warn").mockImplementation(() => {});
            await openForm();
            await loadMore();
            await choose(1);
            histories.lookupsFail = true;
            await clickSwitch();
            expect(isSimple()).toBe(true);
            histories.lookupsFail = false;
            await switchForm();
            expect(shown()).toEqual(["1: item 1"]);
        });

        it("still compares a rerun with the original dataset", async () => {
            const isChanged = () => wrapper.find(".form-input-changed-input-badge").exists();
            await openForm({}, { requestState: { reads: { src: "hda", id: "first-1" } }, isRerun: true });
            expect(isChanged()).toBe(false);
            await choose(4);
            expect(isChanged()).toBe(true);
            await switchForm();
            await switchForm();
            expect(shown()).toEqual(["4: item 4"]);
            expect(isChanged()).toBe(true);
        });
    });

    describe("from a request", () => {
        const request = (...ids: string[]) => ({
            requestState: { reads: { values: ids.map((id) => ({ src: "hda", id })) } },
        });

        beforeEach(() => {
            histories.add(...[1, 2, 3, 4, 5].map((hid) => ({ hid })));
        });

        it("opens the expanded form with the older dataset that it names", async () => {
            await openForm({}, { ...request("first-1"), preferSimpleForm: false });
            expect(shown()).toEqual(["1: item 1"]);
        });

        it.each([
            ["a dataset", { src: "hda", id: "first-1" }, ["1: item 1"]],
            [
                "a list of datasets",
                [1, 2].map((hid) => ({ src: "hda", id: `first-${hid}` })),
                ["1: item 1", "2: item 2"],
            ],
            ["a library dataset", { src: "ldda", id: "library" }, ["Library dataset (as dataset)"]],
        ])("keeps %s that it names as the API does", async (_what, requested, expected) => {
            await openForm({}, { requestState: { reads: requested } });
            expect(shown()).toEqual(expected);
            histories.add({ hid: 6 }, { hid: 7 }, { hid: 8 });
            await reload();
            expect(shown()).toEqual(expected);
            expect(errors()).toEqual([]);
            expect(await run()).toEqual([requested].flat().map(({ id }) => id));
        });

        it.each([[[]], [[null]], [null]])("starts an optional input empty if it asks for %j", async (requested) => {
            await openForm({ optional: true }, { requestState: { reads: requested } });
            expect(shown()).toEqual(["Nothing selected"]);
            expect(errors()).toEqual([]);
        });

        it.each([
            [{ src: "ldda", id: "library" }, "A library dataset doesn't fit this input. Please choose another one."],
            [{ src: "ld", id: "library" }, "The chosen dataset isn't in this history. Please choose again."],
        ])("refuses %j for a collection input", async (requested, message) => {
            await openForm(COLLECTION_INPUT, { requestState: { reads: requested } });
            expect(shown()).toEqual([]);
            expect(errors()).toEqual([message]);
            expect(await run()).toBeUndefined();
        });

        it("keeps every one of several datasets", async () => {
            await openForm({}, request("first-1", "first-2", "first-5"));
            expect(shown()).toEqual(["1: item 1", "2: item 2", "5: item 5"]);
            histories.add({ hid: 6 }, { hid: 7 }, { hid: 8 });
            await reload();
            expect(shown()).toEqual(["1: item 1", "2: item 2", "5: item 5"]);
        });

        it("has every one of several datasets once the user goes to their history", async () => {
            await openForm({}, request("other-1", "other-2"));
            expect(shown()).toEqual([]);
            expect(await run()).toBeUndefined();
            histories.histories.other!.push(...[1, 2].map((hid) => ({ hid, type: "dataset" as const })));
            await switchHistory("other");
            expect(shown()).toEqual(["1: item 1", "2: item 2"]);
            expect(await run()).toEqual(["other-1", "other-2"]);
        });

        it("keeps a dataset that was chosen during the lookup of another one", async () => {
            await openForm({}, request("first-1"));
            await choose(3);
            histories.add({ hid: 6 }, { hid: 7 }, { hid: 8 });
            histories.beforeNextLookupAnswer = () => choose(4);
            await reload();
            await settle();
            expect(offered()).toContain("8: item 8");
            expect(shown()).toEqual(["4: item 4"]);
        });

        it("keeps the choice if the lookup fails, until the history is switched", async () => {
            vi.spyOn(console, "warn").mockImplementation(() => {});
            await openForm({}, request("first-1"));
            histories.lookupsFail = true;
            await reload();
            expect(shown()).toEqual(["1: item 1"]);
            expect(errors()).toEqual([]);
            await switchHistory("other");
            expect(shown()).toEqual([]);
            expect(await run()).toBeUndefined();
            await choose(8);
            expect(await run()).toEqual(["other-8"]);
        });

        it("opens without the dataset if the first lookup fails", async () => {
            vi.spyOn(console, "warn").mockImplementation(() => {});
            histories.lookupsFail = true;
            await openForm({}, request("first-1"));
            expect(shown()).toEqual([]);
            expect(await run()).toBeUndefined();
            await choose(5);
            expect(await run()).toEqual(["first-5"]);
        });

        it("doesn't run with only some of several datasets", async () => {
            await openForm({}, request("first-1", "first-5", "other-8"));
            expect(shown()).toEqual([]);
            expect(errors()).toEqual([NOT_IN_HISTORY]);
            expect(await run()).toBeUndefined();
        });

        it("ignores an older answer that arrives after a newer one", async () => {
            await openForm({}, request("first-1"));
            await choose(5);
            let answerLate = () => {};
            histories.beforeNextLookupAnswer = () => new Promise((resolve) => (answerLate = resolve));
            await choose(3);
            histories.add({ hid: 6 }, { hid: 7 }, { hid: 8 });
            await reload();
            histories.add({ hid: 9 });
            await reload();
            expect(offered()).toContain("9: item 9");
            answerLate();
            await settle();
            expect(offered()).toContain("9: item 9");
            expect(shown()).toEqual(["3: item 3"]);
        });
    });
});
