import { createTestingPinia } from "@pinia/testing";
import { getLocalVue } from "@tests/vitest/helpers";
import { shallowMount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { describe, expect, it, vi } from "vitest";

import { HttpResponse, useServerMock } from "@/api/client/__mocks__";

import WorkflowRunDefaultStep from "./WorkflowRunDefaultStep.vue";
import FormDisplay from "@/components/Form/FormDisplay.vue";
import FormMessage from "@/components/Form/FormMessage.vue";

const { server, http } = useServerMock();

const localVue = getLocalVue();

function collectionInput(hdca) {
    return { name: "f1", type: "data_collection", options: { hdca } };
}

function mountStep(inputs) {
    return shallowMount(WorkflowRunDefaultStep, {
        propsData: {
            model: { id: "tool_id", version: "1.0", index: 0, fixed_title: "step", inputs },
            validationScrollTo: [],
            historyId: "history_id",
        },
        localVue,
        pinia: createTestingPinia({ createSpy: vi.fn }),
    });
}

describe("WorkflowRunDefaultStep", () => {
    it("keeps both entries of a collection loaded on the same page", async () => {
        const listed = { id: "hdca1", hid: 1, name: "listed", src: "hdca" };
        const nested = { id: "hdca9", hid: 9, name: "nested", src: "hdca" };
        const nestedMapped = { ...nested, map_over_type: "list" };
        server.use(
            http.untyped.post("/api/tools/tool_id/build", () => {
                return HttpResponse.json({ inputs: [collectionInput([nested, nestedMapped])] });
            }),
        );
        const wrapper = mountStep([collectionInput([listed])]);

        wrapper.vm.onLoadMore({ name: "f1", src: "hdca", offset: 1, limit: 2 });
        await flushPromises();

        expect(wrapper.vm.modelInputs[0].options.hdca).toEqual([listed, nested, nestedMapped]);
    });

    it("keeps or reports as missing the chosen items that the server leaves out of the new options", async () => {
        const older = { id: "hda1", hid: 1, name: "older", src: "hda", keep: true };
        const input = (name, type, options, pinned) => ({ name, type, options, pinned });
        server.use(
            http.untyped.post("/api/tools/tool_id/build", () => {
                return HttpResponse.json({
                    inputs: [
                        input("dataset", "data", { hda: [] }, { hda: [older] }),
                        input("collection", "data_collection", { hdca: [] }, { hdca: [] }),
                        input("other_history", "data", { hda: [] }, { hda: [] }),
                    ],
                });
            }),
            http.untyped.get("/api/histories/history_id/contents", ({ request }) => {
                expect(new URL(request.url).searchParams.get("qv")).toBe("dataset_collection-hdca2,dataset-hda3");
                return HttpResponse.json([
                    { id: "hdca2", hid: 2, name: "older list", history_content_type: "dataset_collection" },
                ]);
            }),
        );
        const wrapper = mountStep([
            input("dataset", "data", { hda: [older] }),
            input("collection", "data_collection", { hdca: [] }),
            input("other_history", "data", { hda: [] }),
        ]);

        const values = {
            dataset: { values: [{ id: "hda1", src: "hda" }] },
            collection: { values: [{ id: "hdca2", src: "hdca" }] },
            other_history: { values: [{ id: "hda3", src: "hda" }] },
        };
        wrapper.findComponent(FormDisplay).vm.$emit("onChange", values, true);
        await flushPromises();
        await flushPromises();

        const [dataset, collection, otherHistory] = wrapper.findComponent(FormDisplay).props("inputs");
        expect(dataset).toMatchObject({ pinned: { hda: [older] } });
        expect(collection).toMatchObject({ pinned: { hdca: [{ id: "hdca2", hid: 2, name: "older list" }] } });
        expect(otherHistory.missing).toMatchObject(values.other_history.values);
    });

    it("keeps a library dataset, which isn't in any history", async () => {
        const chosen = { id: "ldda1", src: "ldda" };
        const option = { ...chosen, name: "library dataset", tags: [], keep: true };
        const input = (ldda) => ({ name: "dataset", type: "data", options: { hda: [], ldda } });
        server.use(
            http.untyped.post("/api/tools/tool_id/build", () => HttpResponse.json({ inputs: [input([option])] })),
        );
        const wrapper = mountStep([input([])]);
        const form = wrapper.findComponent(FormDisplay);
        form.vm.$emit("onChange", { dataset: { values: [chosen] } }, true);
        await vi.waitFor(() => expect(form.props("inputs")[0].options.ldda).toMatchObject([option]));
        expect(form.props("inputs")[0].missing).toEqual([]);
        expect(form.props("inputs")[0].pinned).toEqual({});
    });

    it("keeps the present options if the lookup of the chosen item fails, until the history is switched", async () => {
        vi.spyOn(console, "warn").mockImplementation(() => {});
        const input = (id) => ({ name: "dataset", type: "data", options: { hda: [{ id, src: "hda" }] } });
        server.use(
            http.untyped.post("/api/tools/tool_id/build", () => HttpResponse.json({ inputs: [input("newer")] })),
            http.untyped.get("/api/histories/:id/contents", () => HttpResponse.json({}, { status: 500 })),
        );
        const wrapper = mountStep([input("chosen")]);
        const form = wrapper.findComponent(FormDisplay);
        form.vm.$emit("onChange", { dataset: { values: [{ id: "chosen", src: "hda" }] } }, true);
        await vi.waitFor(() => expect(console.warn).toHaveBeenCalledOnce());
        await flushPromises();
        expect(form.props("inputs")).toMatchObject([input("chosen")]);
        await wrapper.setProps({ historyId: "other_history_id" });
        await vi.waitFor(() => expect(form.props("inputs")).toMatchObject([input("newer")]));
    });

    it("ignores an older answer whose lookup ends after a newer one", async () => {
        const input = (id) => ({ name: "dataset", type: "data", options: { hda: [{ id, hid: 1, src: "hda" }] } });
        const answers = ["older", "newer"];
        let endOlderLookup;
        server.use(
            http.untyped.post("/api/tools/tool_id/build", () =>
                HttpResponse.json({ inputs: [input(answers.shift())] }),
            ),
            http.untyped.get("/api/histories/history_id/contents", async () => {
                if (!endOlderLookup) {
                    await new Promise((resolve) => (endOlderLookup = resolve));
                }
                return HttpResponse.json([]);
            }),
        );
        const wrapper = mountStep([input("first")]);
        const form = wrapper.findComponent(FormDisplay);
        const choose = () => form.vm.$emit("onChange", { dataset: { values: [{ id: "chosen", src: "hda" }] } }, true);
        const offered = () => form.props("inputs")[0].options.hda[0].id;
        choose();
        await vi.waitFor(() => expect(endOlderLookup).toBeDefined());
        choose();
        await vi.waitFor(() => expect(offered()).toBe("newer"));
        endOlderLookup();
        await new Promise((resolve) => setTimeout(resolve, 20));
        expect(offered()).toBe("newer");
    });

    it("scrolls on from the first page once new options have replaced the loaded pages", async () => {
        const option = (hid) => ({ id: `hda${hid}`, hid, name: `dataset ${hid}`, src: "hda" });
        const page = (offset) => ({
            name: "dataset",
            type: "data",
            options: { hda: [option(offset)] },
            options_meta: { hda: { offset, limit: 1, has_more: true } },
        });
        server.use(
            http.untyped.post("/api/tools/tool_id/build", async ({ request }) => {
                const { options_pagination } = await request.json();
                return HttpResponse.json({ inputs: [page(options_pagination?.dataset.hda.offset ?? 0)] });
            }),
        );
        const wrapper = mountStep([page(0)]);
        const form = wrapper.findComponent(FormDisplay);
        form.vm.$emit("load-more", { name: "dataset", src: "hda", offset: 1, limit: 1 });
        await vi.waitFor(() => expect(form.props("inputs")[0].options.hda).toHaveLength(2));
        expect(form.props("inputs")[0].options_meta.hda.offset).toBe(1);
        form.vm.$emit("onChange", {}, true);
        await vi.waitFor(() => expect(form.props("inputs")[0].options.hda).toHaveLength(1));
        expect(form.props("inputs")[0].options_meta.hda.offset).toBe(0);
    });

    it("takes new options after the user has switched to another case of a conditional", async () => {
        const input = (name, id) => ({ name, type: "data", options: { hda: [{ id, src: "hda" }] } });
        const inputs = (selectedCase, id) => [
            {
                name: "mode",
                type: "conditional",
                test_param: { name: "selector", type: "select", value: selectedCase, options: [] },
                cases: ["a", "b"].map((value) => ({ value, inputs: [input(`input_${value}`, id)] })),
            },
            input("dataset", id),
        ];
        server.use(
            http.untyped.post("/api/tools/tool_id/build", () => HttpResponse.json({ inputs: inputs("b", "newer") })),
        );
        const wrapper = mountStep(inputs("a", "older"));
        const form = wrapper.findComponent(FormDisplay);
        form.vm.$emit("onChange", { "mode|selector": "b" }, true);
        await vi.waitFor(() => expect(form.props("inputs")[1]).toMatchObject(input("dataset", "newer")));
        expect(wrapper.findComponent(FormMessage).props("message")).toBeNull();
    });
});
