import { computed, type Ref, watch } from "vue";

import type { useStepActions } from "@/components/Workflow/Editor/Actions/stepActions";
import {
    connectedInputsKey,
    formDataPayload,
    stepStatePayload,
} from "@/components/Workflow/Editor/modules/buildModule";
import { getModule } from "@/components/Workflow/Editor/modules/services";
import type { WorkflowStateStore } from "@/stores/workflowEditorStateStore";
import type { WorkflowStepStore } from "@/stores/workflowStepStore";
import { LastQueue } from "@/utils/lastQueue";

/**
 * Rebuilds the modules of the editor's steps with build_module: from the tool form values the
 * user enters, and, for a tool step, from its tool state when its connections change, which only
 * refreshes its outputs.
 *
 * Form edits and refreshes of a step share its queue, and each reads the step when it starts, so a
 * refresh that replaces a queued form edit applies that edit, and a refresh queued behind a form
 * edit sees the edit's result.
 */
export function useStepModuleBuilds(
    stepStore: WorkflowStepStore,
    stateStore: WorkflowStateStore,
    stepActions: ReturnType<typeof useStepActions>,
    loadingWorkflow: Ref<boolean>,
) {
    const queue = new LastQueue();
    /** Each step's latest tool form values, until a build_module request applies them. */
    const pendingFormData = new Map<number, object>();

    /** Rebuilds a step's module from the tool form values `formData`. */
    function setFormData(stepId: number, formData: object) {
        pendingFormData.set(stepId, formData);
        return buildStepModule(stepId);
    }

    function buildStepModule(stepId: number) {
        return queue.enqueue(() => rebuildStepModule(stepId), {}, stepId);
    }

    /** Rebuilds a step's module, from its pending tool form values if any, otherwise its outputs only. */
    async function rebuildStepModule(stepId: number) {
        const formData = pendingFormData.get(stepId);
        pendingFormData.delete(stepId);
        const step = stepStore.getStep(stepId);
        if (formData) {
            const data = await getModule(formDataPayload(step, formData), stepId, stateStore.setLoadingState);
            stepActions.updateStep(stepId, {
                content_id: data.content_id,
                inputs: data.inputs,
                outputs: data.outputs,
                config_form: data.config_form,
                tool_state: data.tool_state,
                tool_version: data.tool_version,
                errors: data.errors,
            });
            return;
        }
        const payload = step && stepStatePayload(step);
        if (!payload) {
            return;
        }
        const data = await getModule(payload, stepId, stateStore.setLoadingState);
        const current = stepStore.getStep(stepId);
        // The outputs follow from the step's state and connections, which undo-redo tracks. An output
        // that goes away keeps its connections, which the editor shows as invalid.
        if (current && JSON.stringify(current.outputs) !== JSON.stringify(data.outputs)) {
            stepStore.updateStep({ ...current, outputs: data.outputs });
        }
    }

    /** The connected inputs of each tool step, by step id. */
    const toolStepConnectedInputs = computed(() => {
        const connectedInputs: Record<string, string> = {};
        Object.values(stepStore.steps).forEach((step) => {
            if (step.type === "tool") {
                connectedInputs[step.id] = connectedInputsKey(step);
            }
        });
        return connectedInputs;
    });

    // A tool step's outputs may depend on which of its inputs are connected (an output filter can
    // read an optional dataset input), so refresh them when a connection to the step is added or
    // removed, however that happens: by the user, by undo-redo or by removing another step.
    watch(toolStepConnectedInputs, (current, previous) => {
        if (loadingWorkflow.value) {
            return;
        }
        Object.entries(current).forEach(([stepId, connectedInputs]) => {
            const before = previous[stepId];
            if (before !== undefined && before !== connectedInputs) {
                // A failed refresh shows on the step through its loading state.
                buildStepModule(Number(stepId)).catch(() => undefined);
            }
        });
    });

    return { setFormData };
}
