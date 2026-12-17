import { describe, expect, it } from "vitest";

import type { Step } from "@/stores/workflowStepStore";

import { connectedInputsKey, refreshOutputsPayload } from "./buildModule";

function toolStep(partial: Partial<Step> = {}): Step {
    return {
        id: 1,
        type: "tool",
        name: "tool",
        content_id: "cat1",
        tool_state: {},
        input_connections: {},
        inputs: [],
        outputs: [],
        config_form: { id: "cat1", version: "1.0" },
        outputs_depend_on_connections: true,
        ...partial,
    };
}

describe("buildModule", () => {
    it("refreshes only tool steps whose outputs depend on their connections and whose tool is loaded", () => {
        expect(refreshOutputsPayload(toolStep())).toMatchObject({ refresh_outputs: true, input_connections: {} });
        expect(refreshOutputsPayload(toolStep({ in: { a: { default: 1 } } }))).toMatchObject({
            in: { a: { default: 1 } },
        });
        const postJobActions = {
            AssertOutputPresentActionout_1: {
                action_type: "AssertOutputPresentAction",
                output_name: "out_1",
                action_arguments: {},
            },
        };
        expect(refreshOutputsPayload(toolStep({ post_job_actions: postJobActions }))).toMatchObject({
            post_job_actions: postJobActions,
        });
        expect(refreshOutputsPayload(toolStep({ outputs_depend_on_connections: undefined }))).toBeUndefined();
        expect(refreshOutputsPayload(toolStep({ config_form: {} }))).toBeUndefined();
        expect(refreshOutputsPayload(toolStep({ type: "subworkflow" }))).toBeUndefined();
    });

    it("keys a step by which of its inputs are connected", () => {
        const link = { id: 0, output_name: "out" };
        const key = (input_connections: Step["input_connections"]) =>
            connectedInputsKey(toolStep({ input_connections }));

        expect(key({ a: link })).not.toBe(key({}));
        expect(key({ a: link, b: link })).not.toBe(key({ a: link }));
        // not by the order of the inputs, how many links an input has, or emptied inputs
        expect(key({ b: [link], a: link })).toBe(key({ a: link, b: link }));
        expect(key({ a: [link, { id: 2, output_name: "x" }] })).toBe(key({ a: link }));
        expect(key({ a: link, b: [], c: undefined })).toBe(key({ a: link }));
    });
});
