import { getLocalVue } from "@tests/vitest/helpers";
import { shallowMount, type Wrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { HttpResponse, useServerMock } from "@/api/client/__mocks__";
import { useInvocationStore } from "@/stores/invocationStore";

import WorkflowInvocationFeedback from "./WorkflowInvocationFeedback.vue";
import WorkflowInvocationStep from "./WorkflowInvocationStep.vue";

const INVOCATION_ID = "invocation";
const SUBWORKFLOW_INVOCATION_ID = "subworkflow-invocation";
const WORKFLOW = {
    id: "workflow",
    version: 0,
    steps: {
        0: { id: 0, type: "tool", label: "fails" },
        1: { id: 1, type: "tool", label: "waits" },
        2: { id: 2, type: "subworkflow", label: "waiting_subworkflow" },
    },
};
const INVOCATION = {
    id: INVOCATION_ID,
    workflow_id: "workflow-instance",
    steps: [
        { order_index: 0, job_id: "failed-job", subworkflow_invocation_id: null },
        { order_index: 1, job_id: "waiting-job", subworkflow_invocation_id: null },
        { order_index: 2, job_id: null, subworkflow_invocation_id: SUBWORKFLOW_INVOCATION_ID },
    ],
};

const localVue = getLocalVue();
const { server, http } = useServerMock();

/** The server's job states, by the id of the invocation or of the step's job */
let jobStates: Record<string, Record<string, number>>;

function jobsSummary<Model extends "WorkflowInvocation" | "Job">(id: string, model: Model) {
    return { id, model, populated_state: "ok" as const, states: jobStates[id]! };
}

describe("WorkflowInvocationFeedback while it stays open", () => {
    beforeEach(() => {
        setActivePinia(createPinia());
        jobStates = {
            [INVOCATION_ID]: { error: 1, paused: 2 },
            [SUBWORKFLOW_INVOCATION_ID]: { paused: 1 },
            "failed-job": { error: 1 },
            "waiting-job": { paused: 1 },
        };
        server.use(
            http.get("/api/invocations/{invocation_id}/jobs_summary", ({ params }) =>
                HttpResponse.json(jobsSummary(params.invocation_id, "WorkflowInvocation")),
            ),
            // Untyped, because WORKFLOW only has the fields that the component needs
            http.untyped.get("/api/workflows/workflow-instance", () => HttpResponse.json(WORKFLOW)),
            http.untyped.get("/api/workflows/workflow/download", () => HttpResponse.json(WORKFLOW)),
        );
    });

    it("adds a subworkflow step once a job in it fails", async () => {
        const wrapper = await mountFeedback();
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error" }));

        jobStates[INVOCATION_ID] = { error: 2, paused: 1 };
        jobStates[SUBWORKFLOW_INVOCATION_ID] = { error: 1 };
        await pollJobStates(wrapper);
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error", waiting_subworkflow: "error" }));
    });

    it("adds a paused step once its job is deleted, and shows it as deleted", async () => {
        const wrapper = await mountFeedback();
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error" }));

        jobStates[INVOCATION_ID] = { error: 1, deleted: 1, paused: 1 };
        jobStates["waiting-job"] = { deleted: 1 };
        await pollJobStates(wrapper);
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error", waits: "deleted" }));
    });
});

async function mountFeedback() {
    await useInvocationStore().fetchInvocationJobsSummaryForId({ id: INVOCATION_ID });
    const wrapper = shallowMount(WorkflowInvocationFeedback as object, {
        propsData: {
            invocationId: INVOCATION_ID,
            invocation: INVOCATION,
            stepsJobsSummary: stepsJobsSummary(),
            invocationMessages: [],
        },
        localVue,
    });
    // Waits for the component's own request, so that it can't pick up states that a test sets later
    await useInvocationStore().fetchInvocationJobsSummaryForId({ id: SUBWORKFLOW_INVOCATION_ID });
    return wrapper;
}

/** Updates the component like the page around it does when it polls */
async function pollJobStates(wrapper: Wrapper<Vue>) {
    await useInvocationStore().fetchInvocationJobsSummaryForId({ id: INVOCATION_ID });
    await wrapper.setProps({ stepsJobsSummary: stepsJobsSummary() });
}

function stepsJobsSummary() {
    return ["failed-job", "waiting-job"].map((id) => jobsSummary(id, "Job"));
}

/** The labels of the steps in the tab, with the state that each is shown in */
function shownSteps(wrapper: Wrapper<Vue>) {
    const steps = wrapper.findAllComponents(WorkflowInvocationStep as object).wrappers;
    return Object.fromEntries(steps.map((step) => [step.props("workflowStep").label, step.props("graphStep").state]));
}
