import { getLocalVue } from "@tests/vitest/helpers";
import { shallowMount, type Wrapper } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { HttpResponse, useServerMock } from "@/api/client/__mocks__";
import { useInvocationStore } from "@/stores/invocationStore";

import JobStep from "./JobStep.vue";
import WorkflowInvocationStep from "./WorkflowInvocationStep.vue";

const STEP_ID = "invocation-step";
const POLL_INTERVAL = 3000;
const localVue = getLocalVue();
const { server, http } = useServerMock();

/** The server's states of the step's jobs */
let jobStates: string[];
let requests: number;

describe("WorkflowInvocationStep for a mapped step whose jobs are settled", () => {
    beforeEach(() => {
        setActivePinia(createPinia());
        requests = 0;
        server.use(
            // Untyped, because the response only has the fields that the component needs
            http.untyped.get(`/api/invocations/steps/${STEP_ID}`, () => {
                requests++;
                return HttpResponse.json({
                    id: STEP_ID,
                    state: "scheduled",
                    jobs: jobStates.map((state, index) => ({ id: `job-${index}`, state })),
                    outputs: {},
                    output_collections: {},
                });
            }),
        );
    });

    afterEach(() => {
        vi.useRealTimers();
    });

    it("loads its jobs again when the user cancels the paused one", async () => {
        jobStates = ["ok", "ok", "paused"];
        const wrapper = mountStep({ ok: 2, paused: 1 });
        await vi.waitFor(() => expect(shownJobStates(wrapper)).toEqual(["ok", "ok", "paused"]));

        jobStates = ["ok", "ok", "deleted"];
        await wrapper.setProps({ graphStep: { jobs: { ok: 2, deleted: 1 } } });
        await vi.waitFor(() => expect(shownJobStates(wrapper)).toEqual(["ok", "ok", "deleted"]));
        expect(requests).toBe(2);
    });

    it("loads jobs that changed while it wasn't shown, but not unchanged ones", async () => {
        jobStates = ["ok", "paused"];
        await useInvocationStore().fetchInvocationStepById({ id: STEP_ID });

        mountStep({ ok: 1, paused: 1 });
        await flushPromises();
        expect(requests).toBe(1);

        jobStates = ["ok", "deleted"];
        const wrapper = mountStep({ ok: 1, deleted: 1 });
        await vi.waitFor(() => expect(shownJobStates(wrapper)).toEqual(["ok", "deleted"]));
        expect(requests).toBe(2);
    });

    it("loads jobs that changed while it was collapsed once it's opened", async () => {
        jobStates = ["ok", "paused"];
        const wrapper = mountStep({ ok: 1, paused: 1 }, false);
        await vi.waitFor(() => expect(useInvocationStore().getInvocationStepById(STEP_ID)).toBeTruthy());

        jobStates = ["ok", "deleted"];
        await wrapper.setProps({ graphStep: { jobs: { ok: 1, deleted: 1 } } });
        await flushPromises();
        expect(requests).toBe(1);

        await wrapper.setProps({ expanded: true });
        await vi.waitFor(() => expect(shownJobStates(wrapper)).toEqual(["ok", "deleted"]));
        expect(requests).toBe(2);
    });

    it("keeps loading jobs that are being deleted until they are", async () => {
        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
        jobStates = ["ok", "deleting"];
        const wrapper = mountStep({ ok: 1, deleting: 1 });
        await vi.waitFor(() => expect(shownJobStates(wrapper)).toEqual(["ok", "deleting"]));

        // The page doesn't poll anymore, so `graphStep` stays as it is
        jobStates = ["ok", "deleted"];
        await vi.advanceTimersByTimeAsync(POLL_INTERVAL);
        await vi.waitFor(() => expect(shownJobStates(wrapper)).toEqual(["ok", "deleted"]));

        const requestsUntilDeleted = requests;
        await vi.advanceTimersByTimeAsync(3 * POLL_INTERVAL);
        expect(requests).toBe(requestsUntilDeleted);
    });

    it("doesn't keep loading jobs that were skipped", async () => {
        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
        jobStates = ["ok", "skipped"];
        const wrapper = mountStep({ ok: 1, skipped: 1 });
        await vi.waitFor(() => expect(shownJobStates(wrapper)).toEqual(["ok", "skipped"]));

        await vi.advanceTimersByTimeAsync(3 * POLL_INTERVAL);
        expect(requests).toBe(1);
    });
});

function mountStep(jobs: Record<string, number>, expanded = true) {
    return shallowMount(WorkflowInvocationStep as object, {
        propsData: {
            invocation: { id: "invocation", inputs: {}, steps: [{ id: STEP_ID, order_index: 0 }] },
            workflowStep: { id: 0, type: "tool" },
            graphStep: { jobs },
            expanded,
        },
        stubs: { BTabs: { template: "<div><slot /></div>" }, BTab: { template: "<div><slot /></div>" } },
        localVue,
    });
}

function shownJobStates(wrapper: Wrapper<Vue>) {
    const jobStep = wrapper.findComponent(JobStep as object);
    return jobStep.exists() && jobStep.props("jobs").map((job: { state: string }) => job.state);
}
