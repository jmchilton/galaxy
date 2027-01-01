import { getLocalVue } from "@tests/vitest/helpers";
import { shallowMount, type Wrapper } from "@vue/test-utils";
import flushPromises from "flush-promises";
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
        0: { id: 0, type: "data_input", label: "input" },
        1: { id: 1, type: "tool", label: "fails" },
        2: { id: 2, type: "tool", label: "waits" },
        3: { id: 3, type: "subworkflow", label: "waiting_subworkflow" },
    },
};
const INVOCATION = {
    id: INVOCATION_ID,
    workflow_id: "workflow-instance",
    inputs: { 0: { id: "input-dataset", src: "hda" } },
    input_step_parameters: {},
    steps: [
        { order_index: 0, job_id: null, subworkflow_invocation_id: null },
        { order_index: 1, job_id: "failed-job", subworkflow_invocation_id: null },
        { order_index: 2, implicit_collection_jobs_id: "waiting-jobs", subworkflow_invocation_id: null },
        { order_index: 3, job_id: null, subworkflow_invocation_id: SUBWORKFLOW_INVOCATION_ID },
    ],
};
const INPUT_DATASET = { id: "input-dataset", hid: 1, name: "input", state: "ok" };

const localVue = getLocalVue();
const { server, http } = useServerMock();

/** The server's job states, by the id of the subworkflow's invocation or of the step's job */
let jobStates: Record<string, Record<string, number>>;
let subworkflowRequests: number;

function jobsSummary<Model extends "WorkflowInvocation" | "Job" | "ImplicitCollectionJobs">(id: string, model: Model) {
    return { id, model, populated_state: "ok" as const, states: jobStates[id]! };
}

describe("WorkflowInvocationFeedback while it stays open", () => {
    beforeEach(() => {
        setActivePinia(createPinia());
        jobStates = {
            [SUBWORKFLOW_INVOCATION_ID]: { paused: 1 },
            "failed-job": { error: 1 },
            "waiting-jobs": { ok: 1, paused: 1 },
        };
        subworkflowRequests = 0;
        server.use(
            http.get("/api/invocations/{invocation_id}/jobs_summary", ({ params }) => {
                subworkflowRequests++;
                return HttpResponse.json(jobsSummary(params.invocation_id, "WorkflowInvocation"));
            }),
            // Untyped, because these only have the fields that the component needs
            http.untyped.get("/api/workflows/workflow-instance", () => HttpResponse.json(WORKFLOW)),
            http.untyped.get("/api/workflows/workflow/download", () => HttpResponse.json(WORKFLOW)),
            http.untyped.get("/api/datasets/input-dataset", () => HttpResponse.json(INPUT_DATASET)),
        );
    });

    it("adds a subworkflow step once a job in it fails", async () => {
        const wrapper = await mountFeedback();
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error" }));

        jobStates[SUBWORKFLOW_INVOCATION_ID] = { error: 1 };
        await pollJobStates(wrapper);
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error", waiting_subworkflow: "error" }));
    });

    it("only asks for a subworkflow's job states when jobs in subworkflows changed", async () => {
        const wrapper = await mountFeedback();
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error" }));
        const requestsToOpen = subworkflowRequests;

        jobStates["waiting-jobs"] = { ok: 1, deleted: 1 };
        await pollJobStates(wrapper);
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error", waits: "deleted" }));
        await flushPromises();
        expect(subworkflowRequests).toBe(requestsToOpen);

        jobStates[SUBWORKFLOW_INVOCATION_ID] = { deleted: 1 };
        await pollJobStates(wrapper);
        await vi.waitFor(() => expect(shownSteps(wrapper)).toHaveProperty("waiting_subworkflow", "deleted"));
        expect(subworkflowRequests).toBe(requestsToOpen + 1);
    });

    it("adds a mapped step once its paused job is deleted, and shows it as deleted", async () => {
        const wrapper = await mountFeedback();
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error" }));

        jobStates["waiting-jobs"] = { ok: 1, deleted: 1 };
        await pollJobStates(wrapper);
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error", waits: "deleted" }));
    });

    it("removes a subworkflow step once its only failed job ran again successfully", async () => {
        jobStates[SUBWORKFLOW_INVOCATION_ID] = { ok: 1, error: 1 };
        const wrapper = await mountFeedback();
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error", waiting_subworkflow: "error" }));

        jobStates[SUBWORKFLOW_INVOCATION_ID] = { ok: 2 };
        await pollJobStates(wrapper);
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error" }));
    });

    it("shows the state of a step whose job arrives in the invocation after its job states", async () => {
        jobStates["waiting-jobs"] = { error: 1 };
        const wrapper = await mountFeedback();
        const [inputStep, failedStep, mappedStep, ...otherSteps] = INVOCATION.steps;
        const mappedStepWithoutJobs = { ...mappedStep, implicit_collection_jobs_id: null };
        await wrapper.setProps({
            invocation: { ...INVOCATION, steps: [inputStep, failedStep, mappedStepWithoutJobs, ...otherSteps] },
        });
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error" }));

        await wrapper.setProps({ invocation: INVOCATION });
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error", waits: "error" }));
    });

    it("uses job states that arrive while the workflow's input still loads", async () => {
        let answerRequest = () => {};
        let inputRequests = 0;
        const requested = new Promise<void>((resolveRequested) => {
            server.use(
                http.untyped.get("/api/datasets/input-dataset", async () => {
                    inputRequests++;
                    resolveRequested();
                    await new Promise<void>((resolve) => (answerRequest = resolve));
                    return HttpResponse.json(INPUT_DATASET);
                }),
            );
        });
        const wrapper = await mountFeedback();
        await requested;

        jobStates["waiting-jobs"] = { ok: 1, deleted: 1 };
        await pollJobStates(wrapper);
        answerRequest();
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error", waits: "deleted" }));
        expect(inputRequests).toBe(1);
    });

    it("still updates the other steps when the workflow's input can't be loaded", async () => {
        const logged = vi.spyOn(console, "error").mockImplementation(() => {});
        server.use(
            http.untyped.get("/api/datasets/input-dataset", () =>
                HttpResponse.json({ err_msg: "No access", err_code: 403 }, { status: 403 }),
            ),
        );
        // The input is only requested once its step has started, here after the tab has loaded
        const wrapper = await mountFeedback({ ...INVOCATION, steps: INVOCATION.steps.slice(1) });
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error" }));

        jobStates["waiting-jobs"] = { ok: 1, deleted: 1 };
        await wrapper.setProps({ invocation: INVOCATION, stepsJobsSummary: stepsJobsSummary() });
        await vi.waitFor(() => expect(shownSteps(wrapper)).toEqual({ fails: "error", waits: "deleted" }));
        await vi.waitFor(() => expect(logged).toHaveBeenCalled());
        logged.mockRestore();
    });
});

async function mountFeedback(invocation = INVOCATION) {
    const wrapper = shallowMount(WorkflowInvocationFeedback as object, {
        propsData: {
            invocationId: INVOCATION_ID,
            invocation,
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
    await wrapper.setProps({ stepsJobsSummary: stepsJobsSummary() });
}

/** Like the server's, this includes the steps inside subworkflows. This subworkflow has one, with all its jobs. */
function stepsJobsSummary() {
    return [
        jobsSummary("failed-job", "Job"),
        jobsSummary("waiting-jobs", "ImplicitCollectionJobs"),
        { ...jobsSummary(SUBWORKFLOW_INVOCATION_ID, "ImplicitCollectionJobs"), id: "subworkflow-jobs" },
    ];
}

/** The labels of the steps in the tab, with the state that each is shown in */
function shownSteps(wrapper: Wrapper<Vue>) {
    const steps = wrapper.findAllComponents(WorkflowInvocationStep as object).wrappers;
    return Object.fromEntries(steps.map((step) => [step.props("workflowStep").label, step.props("graphStep").state]));
}
