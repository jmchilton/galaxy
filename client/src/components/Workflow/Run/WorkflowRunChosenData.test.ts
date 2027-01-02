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

/** Histories as the requests of the run form see them */
class FakeHistories {
    histories: Record<string, Item[]> = { first: [], other: [] };
    current = "first";
    stepLabel: string | null = "reads";
    lookups = 0;

    add(...items: Array<Partial<Item> & { hid: number }>) {
        this.histories[this.current]!.push(...items.map((item) => ({ type: "dataset" as const, ...item })));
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
        };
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
            http.untyped.get("/api/histories/:id/contents", ({ request, params }) => {
                const query = new URL(request.url).searchParams;
                const historyId = params.id as string;
                expect(query.get("q")).toBe("type_id-in");
                this.lookups++;
                const typeIds = query.get("qv")!.split(",");
                const items = this.histories[historyId]!.filter((item) =>
                    typeIds.includes(`${item.type}-${historyId}-${item.hid}`),
                ).map((item) => this.summary(item, historyId));
                return HttpResponse.json(items);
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

    async function choose(hid: number) {
        const option = wrapper
            .findAll(".multiselect__option")
            .wrappers.find((element) => element.text().startsWith(`${hid}:`));
        await option!.trigger("click");
        await settle();
    }

    const errors = () => wrapper.findAll(".ui-form-error-text").wrappers.map((element) => element.text());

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
});
