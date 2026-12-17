import { describe, expect, it } from "vitest";

import type { Step } from "@/stores/workflowStepStore";

import { connectedInputsKey, formDataPayload, stepRuntimeInputs, stepStatePayload } from "./buildModule";

function toolStep(partial: Partial<Step> = {}): Step {
    return {
        id: 1,
        type: "tool",
        name: "tool",
        content_id: "cat1",
        tool_state: { input_2: { __class__: "RuntimeValue" } },
        input_connections: {},
        inputs: [],
        outputs: [],
        config_form: { id: "cat1", version: "1.0", uuid: undefined },
        ...partial,
    };
}

describe("buildModule", () => {
    it("sends a tool step's connections and step defaults", () => {
        const input_connections = { input_1: [{ id: 0, output_name: "out" }] };
        expect(stepRuntimeInputs(toolStep({ input_connections }))).toEqual({ input_connections });
        const stepIn = { input_2: { default: 5 } };
        expect(stepRuntimeInputs(toolStep({ input_connections, in: stepIn }))).toEqual({
            input_connections,
            in: stepIn,
        });
    });

    it("sends no connections for other steps", () => {
        expect(stepRuntimeInputs(toolStep({ type: "subworkflow" }))).toEqual({});
        expect(formDataPayload(toolStep({ type: "data_input" }), { inputs: {} })).toEqual({ inputs: {} });
    });

    it("adds the connections to form values", () => {
        expect(formDataPayload(toolStep(), { tool_id: "cat1", inputs: { a: 1 } })).toEqual({
            tool_id: "cat1",
            inputs: { a: 1 },
            input_connections: {},
        });
        expect(formDataPayload(undefined, { inputs: {} })).toEqual({ inputs: {} });
    });

    it("refreshes a step from its tool state only if its tool is loaded", () => {
        expect(stepStatePayload(toolStep())).toEqual({
            type: "tool",
            tool_id: "cat1",
            tool_uuid: undefined,
            tool_version: "1.0",
            tool_state: { input_2: { __class__: "RuntimeValue" } },
            input_connections: {},
        });
        expect(stepStatePayload(toolStep({ config_form: undefined }))).toBeUndefined();
        expect(stepStatePayload(toolStep({ config_form: {} }))).toBeUndefined();
        expect(stepStatePayload(toolStep({ type: "subworkflow" }))).toBeUndefined();
    });

    it("keys a step by its connected inputs", () => {
        const link = { id: 0, output_name: "out" };
        const key = connectedInputsKey(toolStep({ input_connections: { b: [link], a: link } }));
        expect(key).toBe(JSON.stringify(["a", "b"]));
        expect(connectedInputsKey(toolStep({ input_connections: { a: link, b: [], c: undefined } }))).toBe(
            JSON.stringify(["a"]),
        );
        expect(connectedInputsKey(toolStep({ input_connections: { a: [link, { id: 2, output_name: "x" }] } }))).toBe(
            JSON.stringify(["a"]),
        );
    });
});
