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
        expect(refreshOutputsPayload(toolStep({ outputs_depend_on_connections: undefined }))).toBeUndefined();
        expect(refreshOutputsPayload(toolStep({ config_form: {} }))).toBeUndefined();
        expect(refreshOutputsPayload(toolStep({ type: "subworkflow" }))).toBeUndefined();
    });

    it("keys a step by its connected inputs", () => {
        const link = { id: 0, output_name: "out" };
        expect(connectedInputsKey(toolStep({ input_connections: { b: [link], a: link } }))).toBe(
            JSON.stringify(["a", "b"]),
        );
        expect(connectedInputsKey(toolStep({ input_connections: { a: link, b: [], c: undefined } }))).toBe(
            JSON.stringify(["a"]),
        );
        expect(connectedInputsKey(toolStep({ input_connections: { a: [link, { id: 2, output_name: "x" }] } }))).toBe(
            JSON.stringify(["a"]),
        );
    });
});
