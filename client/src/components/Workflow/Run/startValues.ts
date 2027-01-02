import type { WorkflowInvocationRequestInputs } from "@/api/invocations";
import type { ValueOrigin } from "@/components/Form/Elements/FormData/types";

import { isWorkflowInput } from "../constants";
import { isDataStep } from "./model";

interface FormInput {
    value?: any;
    optional?: boolean;
    /** What the request asked for, as `value` can be what the user has entered since */
    requested_value?: any;
    value_origin?: ValueOrigin;
}

interface WorkflowInputStep {
    step_index: number;
    step_label?: string | null;
    step_type: any;
    inputs: FormInput[];
}

interface RunModel {
    steps: WorkflowInputStep[];
    wpInputs: Record<string, FormInput>;
}

/** Form values by step index, and by name for workflow parameters */
export type InputValues = Record<string, any>;

function getWorkflowInputs(model: RunModel) {
    return model.steps.flatMap((step, position) => {
        const [input] = step.inputs;
        return input && isWorkflowInput(step.step_type) ? [{ step, position, input }] : [];
    });
}

/** Starts the form on the values of a landing request, or of the invocation that is run again */
export function setRequestedValues(model: RunModel, requestState: WorkflowInvocationRequestInputs, isRerun: boolean) {
    for (const { step, position, input } of getWorkflowInputs(model)) {
        const value = getRequestedValue(requestState, isRerun, step, position);
        if (value !== undefined) {
            input.value = value;
        }
        input.requested_value = input.value;
    }
    for (const input of Object.values(model.wpInputs)) {
        input.requested_value = input.value;
    }
}

/** Starts the form on the values that the user has entered in the other form */
export function setEnteredValues(model: RunModel, values: InputValues, origins: Record<string, ValueOrigin>) {
    for (const { step, input } of getWorkflowInputs(model)) {
        if (step.step_index in values) {
            input.value = values[step.step_index];
            input.value_origin = origins[step.step_index];
        }
    }
    for (const [name, input] of Object.entries(model.wpInputs)) {
        if (name in values) {
            input.value = values[name];
        }
    }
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
    const value = findRequestedValue(requestState as Record<string, any>, isRerun, step, stepPosition);
    if (value === undefined || !isDataStep(step)) {
        return value;
    }
    // Optional data inputs left empty on the original run come back as `null` (or arrays containing `null`).
    // `FormData` can't handle those, and they would be sent to the server.
    const items = [value].flat().filter((item) => item !== null && item !== undefined);
    if (!isRerun && items.some((item) => !item.id)) {
        // A landing request can be in the format of the form already, with `values`, or name data by its URL.
        return value;
    }
    return items.length > 0 ? { values: items } : undefined;
}

function findRequestedValue(state: Record<string, any>, isRerun: boolean, step: WorkflowInputStep, position: number) {
    if (!isRerun) {
        return state[step.step_label || String(step.step_index + 1)];
    }
    // For the `WorkflowInvocationRequestModel`, (used in `WorkflowRerun`) if there is no step_label, it does not have
    // `step.step_index + 1` as a label, and has `step.step_index` instead.
    const stateKey = step.step_label || String(step.step_index);
    if (stateKey in state) {
        // request state has the step_label as key
        return state[stateKey];
    }
    if (Object.keys(state)[position] === "") {
        // request state has "" as key on the position of the step
        return Object.values(state)[position];
    }
}
