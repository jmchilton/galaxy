import { createTestingPinia } from "@pinia/testing";
import { getLocalVue } from "@tests/vitest/helpers";
import { shallowMount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { describe, expect, it, vi } from "vitest";

import { HttpResponse, useServerMock } from "@/api/client/__mocks__";

import WorkflowRunDefaultStep from "./WorkflowRunDefaultStep.vue";
import FormDisplay from "@/components/Form/FormDisplay.vue";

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
        expect(otherHistory.missing).toEqual(values.other_history.values);
    });

    it("ignores an older answer that arrives after a newer one", async () => {
        const option = (name) => ({ id: name, hid: 1, name, src: "hda" });
        const input = (name) => ({ name: "dataset", type: "data", options: { hda: [option(name)] } });
        const answers = [];
        server.use(
            http.untyped.post("/api/tools/tool_id/build", async () => {
                const name = await new Promise((resolve) => answers.push(resolve));
                return HttpResponse.json({ inputs: [input(name)] });
            }),
        );
        const wrapper = mountStep([input("first")]);
        const offered = () => wrapper.findComponent(FormDisplay).props("inputs")[0].options.hda[0].name;
        for (const requests of [1, 2]) {
            wrapper.findComponent(FormDisplay).vm.$emit("onChange", {}, true);
            await vi.waitFor(() => expect(answers.length).toBe(requests));
        }
        answers[1]("newer");
        await vi.waitFor(() => expect(offered()).toBe("newer"));
        answers[0]("older");
        await new Promise((resolve) => setTimeout(resolve, 20));
        expect(offered()).toBe("newer");
    });
});
