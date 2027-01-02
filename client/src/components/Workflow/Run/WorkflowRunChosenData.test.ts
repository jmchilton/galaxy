import "@/composables/__mocks__/filter";

import { createTestingPinia } from "@pinia/testing";
import { getLocalVue, injectTestRouter } from "@tests/vitest/helpers";
import { mount, type Wrapper } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AnyHistory } from "@/api";
import { HttpResponse, useServerMock } from "@/api/client/__mocks__";
import { setMockConfig } from "@/composables/__mocks__/config";
import { useFileSourcesStore } from "@/stores/fileSourcesStore";
import { useHistoryItemsStore } from "@/stores/historyItemsStore";
import { useHistoryStore } from "@/stores/historyStore";

import WorkflowRun from "./WorkflowRun.vue";
import WorkflowRunFormSimple from "./WorkflowRunFormSimple.vue";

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

/** Histories as the requests of the run form see them */
class FakeHistories {
    histories: Record<string, Item[]> = { first: [], other: [] };
    current = "first";
    stepLabel: string | null = "reads";
    invocations: Array<{ inputs: Record<string, { values: Array<{ id: string }> } | null> }> = [];
    lookups = 0;
    beforeLookupAnswer?: () => void | Promise<void>;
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

    runData(input: Record<string, unknown>) {
        const isCollection = input.type === "data_collection";
        const offered = this.histories[this.current]!.filter(
            (item) =>
                (item.type === "dataset_collection") === isCollection &&
                !item.deleted &&
                item.visible !== false &&
                (!isCollection || item.collection_type === "list"),
        )
            .sort((a, b) => b.hid - a.hid)
            .slice(0, PAGE_SIZE);
        const src = isCollection ? "hdca" : "hda";
        const options = offered.map((item) => {
            const { id, hid, name } = this.summary(item, this.current);
            return { id, hid, name, src, tags: [], keep: false, batch: false };
        });
        // The server fills in a collection without comparing its type, and nothing if the input is optional.
        const newest = isCollection
            ? this.histories[this.current]!.filter((item) => item.type === "dataset_collection").at(-1)
            : offered[0];
        const initial = input.optional ? undefined : newest;
        return {
            id: "workflow",
            workflow_id: "workflow",
            name: "workflow",
            owner: "user",
            version: 0,
            history_id: this.current,
            has_upgrade_messages: false,
            steps: [
                {
                    step_index: 0,
                    step_type: isCollection ? "data_collection_input" : "data_input",
                    step_label: this.stepLabel,
                    step_name: "Input",
                    output_connections: [],
                    inputs: [
                        {
                            name: "input",
                            type: "data",
                            optional: false,
                            multiple: false,
                            acceptable_extensions: ["txt"],
                            options: { [src]: options },
                            value: initial ? { values: [{ id: `${this.current}-${initial.hid}`, src }] } : null,
                            ...input,
                        },
                    ],
                },
            ],
        };
    }

    handlers(input: Record<string, unknown>) {
        return [
            http.untyped.get("/api/workflows/:id/download", () => HttpResponse.json(this.runData(input))),
            http.untyped.post("/api/workflows/:id/invocations", async ({ request }) => {
                this.invocations.push((await request.json()) as (typeof this.invocations)[number]);
                // Without an invocation in the answer, the form stays open.
                return HttpResponse.json([]);
            }),
            http.untyped.get("/api/histories/:id/contents", async ({ request, params }) => {
                this.lookups++;
                const query = new URL(request.url).searchParams;
                expect(query.get("q")).toBe("type_id-in");
                const typeIds = query.get("qv")!.split(",");
                const historyId = params.id as string;
                const items = this.histories[historyId]!.filter((item) =>
                    typeIds.includes(`${item.type}-${historyId}-${item.hid}`),
                ).map((item) => this.summary(item, historyId));
                await this.beforeLookupAnswer?.();
                return this.lookupsFail ? HttpResponse.json({}, { status: 500 }) : HttpResponse.json(items);
            }),
        ];
    }
}

const COLLECTION_INPUT = { type: "data_collection", collection_types: ["list"] };

describe("choices in the workflow run forms", () => {
    let histories: FakeHistories;
    let wrapper: Wrapper<any>;

    beforeEach(() => {
        histories = new FakeHistories();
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

    async function openForm(input: Record<string, unknown> = {}, props: Record<string, unknown> = {}) {
        server.use(...histories.handlers(input));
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

    async function switchHistory() {
        histories.current = "other";
        setCurrentHistory("other");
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

    async function choose(hid: number) {
        const option = wrapper
            .findAll(".multiselect__option")
            .wrappers.find((element) => element.text().startsWith(`${hid}:`));
        await option!.trigger("click");
        await settle();
    }

    const errors = () => wrapper.findAll(".ui-form-error-text").wrappers.map((element) => element.text());

    /** Clicks the run button and returns the items that the workflow was invoked with, if the form lets it run */
    async function run() {
        histories.invocations = [];
        await wrapper.find("#run-workflow").trigger("click");
        await settle();
        return histories.invocations[0]?.inputs["0"]?.values.map(({ id }) => id);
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

        it("keeps a chosen dataset while the input offers it", async () => {
            histories.add({ hid: 1 }, { hid: 2 });
            await openForm({}, { preferSimpleForm });
            await choose(1);
            histories.add({ hid: 3 });
            await reload();
            expect(shown()).toEqual(["1: item 1"]);
        });

        // The browser tests do the same with datasets.
        it("keeps a chosen collection that newer ones push off the first page", async () => {
            const list = { type: "dataset_collection" as const, collection_type: "list" };
            histories.add({ hid: 1, ...list }, { hid: 2, ...list });
            await openForm(COLLECTION_INPUT, { preferSimpleForm });
            await choose(1);
            histories.add({ hid: 3, ...list }, { hid: 4, ...list }, { hid: 5, ...list });
            await reload();
            expect(shown()).toEqual(["1: item 1"]);
            await reload();
            expect(shown()).toEqual(["1: item 1"]);
            expect(errors()).toEqual([]);
            expect(await run()).toEqual(["first-1"]);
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

        it("leaves the input empty and says why once the chosen dataset is in another history", async () => {
            histories.add({ hid: 1 }, { hid: 2 });
            histories.histories.other!.push({ hid: 8, type: "dataset" });
            await openForm({}, { preferSimpleForm });
            await choose(1);
            await switchHistory();
            expect(shown()).toEqual([]);
            expect(errors()[0]).toContain("isn't in this history");
            await reload();
            expect(shown()).toEqual([]);
            expect(await run()).toBeUndefined();
            await choose(8);
            expect(errors()).toEqual([]);
            expect(await run()).toEqual(["other-8"]);
        });

        it("keeps a chosen dataset that arrived after the form was opened", async () => {
            histories.add({ hid: 1 }, { hid: 2 });
            await openForm({}, { preferSimpleForm });
            await choose(1);
            await reload();
            histories.add({ hid: 3 });
            await reload();
            await choose(3);
            await reload();
            expect(shown()).toEqual(["3: item 3"]);
            expect(errors()).toEqual([]);
        });

        it("starts on the newest dataset again if the user switches histories without having chosen", async () => {
            histories.add({ hid: 1 }, { hid: 2 });
            histories.histories.other!.push({ hid: 8, type: "dataset" });
            await openForm({}, { preferSimpleForm });
            await switchHistory();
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

    it("blocks the run if the dataset of an optional input was deleted", async () => {
        histories.add({ hid: 1 }, { hid: 2 });
        await openForm({ optional: true });
        expect(shown()).toEqual(["Nothing selected"]);
        await choose(1);
        histories.update(1, { deleted: true });
        await reload();
        expect(shown()).toEqual(["1: item 1"]);
        expect(await run()).toBeUndefined();
        await wrapper.find(".multiselect__option").trigger("click");
        await settle();
        expect(shown()).toEqual(["Nothing selected"]);
        await run();
        expect(histories.invocations).toMatchObject([{ inputs: {} }]);
    });

    describe("from a request", () => {
        const request = (...ids: string[]) => ({
            requestState: { reads: { values: ids.map((id) => ({ src: "hda", id })) } },
        });

        beforeEach(() => {
            histories.add(...[1, 2, 3, 4, 5].map((hid) => ({ hid })));
        });

        it("opens a landing page with the older dataset that it names for an optional input", async () => {
            await openForm({ optional: true }, request("first-1"));
            expect(shown()).toEqual(["1: item 1"]);
        });

        it("opens the expanded form with the older dataset that it names", async () => {
            await openForm({}, { ...request("first-1"), preferSimpleForm: false });
            expect(shown()).toEqual(["1: item 1"]);
            await choose(4);
            histories.add({ hid: 6 }, { hid: 7 }, { hid: 8 });
            await reload();
            expect(shown()).toEqual(["4: item 4"]);
        });

        it("starts the expanded form on the requested dataset after another one was chosen in the simple form", async () => {
            await openForm({}, request("first-1"));
            await choose(4);
            await reload();
            await wrapper.findComponent(WorkflowRunFormSimple).vm.$emit("showAdvanced");
            await settle();
            expect(shown()).toEqual(["1: item 1"]);
            expect(errors()).toEqual([]);
        });

        it("keeps the dataset if the user switches to another history and right back", async () => {
            await openForm({}, request("first-1"));
            histories.beforeLookupAnswer = async () => {
                histories.beforeLookupAnswer = undefined;
                histories.current = "first";
                setCurrentHistory("first");
            };
            await switchHistory();
            await settle();
            expect(shown()).toEqual(["1: item 1"]);
            expect(errors()).toEqual([]);
        });

        it("keeps every one of several datasets", async () => {
            await openForm({}, request("first-1", "first-2", "first-5"));
            expect(shown()).toEqual(["1: item 1", "2: item 2", "5: item 5"]);
            histories.add({ hid: 6 }, { hid: 7 }, { hid: 8 });
            await reload();
            expect(shown()).toEqual(["1: item 1", "2: item 2", "5: item 5"]);
        });

        it("keeps a dataset that was chosen during the lookup of another one", async () => {
            await openForm({}, request("first-1"));
            await choose(3);
            histories.add({ hid: 6 }, { hid: 7 }, { hid: 8 });
            histories.beforeLookupAnswer = async () => {
                histories.beforeLookupAnswer = undefined;
                await choose(4);
            };
            await reload();
            await settle();
            expect(offered()).toContain("8: item 8");
            expect(shown()).toEqual(["4: item 4"]);
        });

        it("keeps the choice if the lookup fails, until the history is switched", async () => {
            vi.spyOn(console, "warn").mockImplementation(() => {});
            histories.histories.other!.push({ hid: 8, type: "dataset" });
            await openForm({}, request("first-1"));
            histories.lookupsFail = true;
            await reload();
            expect(shown()).toEqual(["1: item 1"]);
            expect(errors()).toEqual([]);
            await switchHistory();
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
            expect(errors()[0]).toContain("isn't in this history");
            expect(await run()).toBeUndefined();
        });

        it("ignores an older answer that arrives after a newer one", async () => {
            await openForm({}, request("first-1"));
            await choose(5);
            let answerLate = () => {};
            histories.beforeLookupAnswer = () => {
                histories.beforeLookupAnswer = undefined;
                return new Promise<void>((resolve) => (answerLate = resolve));
            };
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
