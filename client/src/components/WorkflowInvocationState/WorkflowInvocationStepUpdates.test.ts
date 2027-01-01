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
/** Holds back the server's answers until it's resolved, if set */
let delayedAnswer: Promise<void> | undefined;

describe("WorkflowInvocationStep loading its jobs", () => {
    beforeEach(() => {
        setActivePinia(createPinia());
        requests = 0;
        delayedAnswer = undefined;
        server.use(
            // Untyped, because the response only has the fields that the component needs
            http.untyped.get(`/api/invocations/steps/${STEP_ID}`, async () => {
                requests++;
                const details = {
                    id: STEP_ID,
                    state: "scheduled",
                    jobs: jobStates.map((state, index) => ({ id: `job-${index}`, state })),
                    outputs: {},
                    output_collections: {},
                };
                await delayedAnswer;
                return HttpResponse.json(details);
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

    it("loads jobs that changed while it wasn't shown", async () => {
        jobStates = ["ok", "paused"];
        await useInvocationStore().fetchInvocationStepById({ id: STEP_ID });

        jobStates = ["ok", "deleted"];
        const wrapper = mountStep({ ok: 1, deleted: 1 });
        await vi.waitFor(() => expect(shownJobStates(wrapper)).toEqual(["ok", "deleted"]));
        expect(requests).toBe(2);
    });

    it("only loads its jobs while it's open", async () => {
        jobStates = ["ok", "paused"];
        const wrapper = mountStep({ ok: 1, paused: 1 }, false);
        await flushPromises();
        expect(requests).toBe(0);

        await wrapper.setProps({ expanded: true });
        await vi.waitFor(() => expect(shownJobStates(wrapper)).toEqual(["ok", "paused"]));
        expect(requests).toBe(1);

        jobStates = ["ok", "deleted"];
        await wrapper.setProps({ expanded: false, graphStep: { jobs: { ok: 1, deleted: 1 } } });
        await flushPromises();
        expect(requests).toBe(1);

        await wrapper.setProps({ expanded: true });
        await vi.waitFor(() => expect(shownJobStates(wrapper)).toEqual(["ok", "deleted"]));
        expect(requests).toBe(2);
    });

    it("loads its jobs again if they changed while they were loading", async () => {
        let answer = () => {};
        delayedAnswer = new Promise((resolve) => (answer = resolve));
        jobStates = ["ok", "paused"];
        const wrapper = mountStep({ ok: 1, paused: 1 });
        await vi.waitFor(() => expect(requests).toBe(1));

        jobStates = ["ok", "deleted"];
        await wrapper.setProps({ graphStep: { jobs: { ok: 1, deleted: 1 } } });
        answer();
        await vi.waitFor(() => expect(shownJobStates(wrapper)).toEqual(["ok", "deleted"]));
        expect(requests).toBe(2);
    });

    it("stops loading a running job when it's closed, and goes on when it's opened again", async () => {
        useFakeTimers();
        jobStates = ["running"];
        const wrapper = mountStep({ running: 1 });
        await vi.waitFor(() => expect(shownJobStates(wrapper)).toEqual(["running"]));
        const requestsUntilShown = requests;
        await passPollIntervals(2);
        expect(requests).toBeGreaterThan(requestsUntilShown);

        await wrapper.setProps({ expanded: false });
        await passPollIntervals(1);
        const requestsUntilClosed = requests;
        await passPollIntervals(3);
        expect(requests).toBe(requestsUntilClosed);

        jobStates = ["ok"];
        await wrapper.setProps({ expanded: true });
        await vi.waitFor(() => expect(shownJobStates(wrapper)).toEqual(["ok"]));
    });

    it("stops loading a running job when it's removed from the page", async () => {
        useFakeTimers();
        jobStates = ["running"];
        const wrapper = mountStep({ running: 1 });
        await vi.waitFor(() => expect(shownJobStates(wrapper)).toEqual(["running"]));

        // The next request is answered after the step is gone
        vi.advanceTimersByTime(POLL_INTERVAL);
        wrapper.destroy();
        await passPollIntervals(1);
        const requestsUntilRemoved = requests;
        await passPollIntervals(3);
        expect(requests).toBe(requestsUntilRemoved);
    });

    it("keeps loading jobs that are being deleted until they are", async () => {
        useFakeTimers();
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
        useFakeTimers();
        jobStates = ["ok", "skipped"];
        const wrapper = mountStep({ ok: 1, skipped: 1 });
        await vi.waitFor(() => expect(shownJobStates(wrapper)).toEqual(["ok", "skipped"]));

        await vi.advanceTimersByTimeAsync(3 * POLL_INTERVAL);
        expect(requests).toBe(1);
    });
});

/** Leaves the timers alone that the mocked server needs */
function useFakeTimers() {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });
}

/** With fake timers, lets the step poll as often as it would, and waits for each answer */
async function passPollIntervals(count: number) {
    for (let i = 0; i < count; i++) {
        await vi.advanceTimersByTimeAsync(POLL_INTERVAL);
        await vi.waitFor(() => expect(useInvocationStore().isLoadingInvocationStep(STEP_ID)).toBe(false));
    }
}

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
