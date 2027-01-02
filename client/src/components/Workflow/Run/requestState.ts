import type { WorkflowInvocationRequestInputs } from "@/api/invocations";

import { isWorkflowInput } from "../constants";

interface WorkflowInputStep {
    step_index: number;
    step_label?: string | null;
    step_type: any;
    inputs: { value?: unknown }[];
}

const DATA_STEP_TYPES = ["data_input", "data_collection_input"];

/** Starts the workflow inputs on the values of a landing request, or of the invocation that is run again */
export function setRequestedValues(
    steps: WorkflowInputStep[],
    requestState: WorkflowInvocationRequestInputs,
    isRerun: boolean,
) {
    steps.forEach((step, position) => {
        const [input] = step.inputs;
        if (input && isWorkflowInput(step.step_type)) {
            const value = getRequestedValue(requestState, isRerun, step, position);
            if (value !== undefined) {
                input.value = value;
            }
        }
    });
}

/**
 * The form value that a landing request or the rerun of an invocation asks for.
 *
 * @param stepPosition - position of the step in the workflow
 * @returns undefined if the request doesn't name the input
 */
function getRequestedValue(
    requestState: WorkflowInvocationRequestInputs,
    isRerun: boolean,
    step: WorkflowInputStep,
    stepPosition: number,
): any {
    const state = requestState as Record<string, any>;
    if (!isRerun) {
        return state[step.step_label || String(step.step_index + 1)];
    }

    // For the `WorkflowInvocationRequestModel`, (used in `WorkflowRerun`) if there is no step_label, it does not have
    // `step.step_index + 1` as a label, and has `step.step_index` instead.
    const stateKey = step.step_label || String(step.step_index);
    let value;
    if (stateKey in state) {
        // request state has the step_label as key
        value = state[stateKey];
    } else if (Object.keys(state)[stepPosition] === "") {
        // request state has "" as key on the position of the step
        value = Object.values(state)[stepPosition];
    }
    if (value === undefined || !DATA_STEP_TYPES.includes(step.step_type)) {
        return value;
    }

    // Note: This is different from workflow landings because `WorkflowInvocationRequestModel`
    //       does not provide an object with `values` property.
    // Optional data inputs left empty on the original run come back as `null` (or
    // arrays containing `null`). Filter those out so we don't poison FormData with
    // `{values: [null]}`, which crashes its `onMounted` hook on `"src" in null` and
    // leaves the bad wrapper in formData to be sent to the server.
    const values = (Array.isArray(value) ? value : [value]).filter((v) => v !== null && v !== undefined);
    return values.length > 0 ? { values } : undefined;
}
