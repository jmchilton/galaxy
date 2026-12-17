import type { Step } from "@/stores/workflowStepStore";

/**
 * What build_module needs to know about the inputs a tool step is given values for when it runs:
 * its connections and its step input defaults. An output whose filter reads an input depends on
 * them; without them the server can't tell an unconnected dataset input from a connected one.
 */
export function stepRuntimeInputs(step: Step): Pick<Step, "input_connections" | "in"> | Record<string, never> {
    if (step.type !== "tool") {
        return {};
    }
    return step.in
        ? { input_connections: step.input_connections, in: step.in }
        : { input_connections: step.input_connections };
}

/** The build_module request for a step's tool form values, with what the step is given at runtime. */
export function formDataPayload(step: Step | undefined, formData: object): object {
    return step ? { ...formData, ...stepRuntimeInputs(step) } : formData;
}

/**
 * The build_module request that refreshes a tool step's outputs from its tool state, or undefined
 * if its outputs don't depend on its connections or its tool isn't loaded (its tool form isn't
 * available, e.g. the tool is missing). It carries the step's post job actions, as the tool form's
 * requests do: an output the step asserts present stays offered when its filters drop it.
 */
export function refreshOutputsPayload(step: Step): object | undefined {
    const toolForm = step.config_form;
    if (step.type !== "tool" || !step.outputs_depend_on_connections || !toolForm?.id) {
        return undefined;
    }
    return {
        type: "tool",
        refresh_outputs: true,
        tool_id: toolForm.id,
        tool_uuid: toolForm.uuid,
        tool_version: toolForm.version,
        tool_state: step.tool_state,
        post_job_actions: step.post_job_actions ?? {},
        ...stepRuntimeInputs(step),
    };
}

/** The names of the step's connected inputs, as a key that changes when that set changes. */
export function connectedInputsKey(step: Step): string {
    const names = Object.entries(step.input_connections ?? {})
        .filter(([, links]) => links !== undefined && (!Array.isArray(links) || links.length > 0))
        .map(([name]) => name)
        .sort();
    return JSON.stringify(names);
}
