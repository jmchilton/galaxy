import { getLocalVue } from "@tests/vitest/helpers";
import { shallowMount, type Wrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { HttpResponse, useServerMock } from "@/api/client/__mocks__";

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
});

function mountStep(jobs: Record<string, number>) {
    return shallowMount(WorkflowInvocationStep as object, {
        propsData: {
            invocation: { id: "invocation", inputs: {}, steps: [{ id: STEP_ID, order_index: 0 }] },
            workflowStep: { id: 0, type: "tool" },
            graphStep: { jobs },
            expanded: true,
        },
        stubs: { BTabs: { template: "<div><slot /></div>" }, BTab: { template: "<div><slot /></div>" } },
        localVue,
    });
}

function shownJobStates(wrapper: Wrapper<Vue>) {
    const jobStep = wrapper.findComponent(JobStep as object);
    return jobStep.exists() && jobStep.props("jobs").map((job: { state: string }) => job.state);
}
