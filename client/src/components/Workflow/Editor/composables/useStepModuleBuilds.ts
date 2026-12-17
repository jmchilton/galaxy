import { computed, nextTick, type Ref, watch } from "vue";

import type { useStepActions } from "@/components/Workflow/Editor/Actions/stepActions";
import {
    connectedInputsKey,
    formDataPayload,
    refreshOutputsPayload,
} from "@/components/Workflow/Editor/modules/buildModule";
import { getModule } from "@/components/Workflow/Editor/modules/services";
import type { WorkflowStateStore } from "@/stores/workflowEditorStateStore";
import type { WorkflowStepStore } from "@/stores/workflowStepStore";
import { LastQueue } from "@/utils/lastQueue";

/**
 * Rebuilds the modules of the editor's steps with build_module: from the tool form values the
 * user enters, and, for a tool step whose outputs depend on its connections, from its tool state
 * when its connections change, which only refreshes its outputs.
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
    /** Each step's latest tool form values, until a build_module request takes them. */
    const pendingFormData = new Map<number, object>();
    /** While positive, the watcher below doesn't refresh steps, see withoutOutputRefreshes. */
    let suspendedOutputRefreshes = 0;

    /** Rebuilds a step's module from the tool form values `formData`. */
    function setFormData(stepId: number, formData: object) {
        pendingFormData.set(stepId, formData);
        return buildStepModule(stepId);
    }

    /** Forgets the form values not sent yet, e.g. when the editor loads another workflow. */
    function discardPendingFormData() {
        pendingFormData.clear();
    }

    /**
     * Runs `load`, which loads steps whose outputs the server computed with the connections they
     * are loaded with, so that the watcher below doesn't refresh them, one request per step.
     */
    async function withoutOutputRefreshes(load: () => unknown) {
        suspendedOutputRefreshes += 1;
        try {
            await load();
            // Let the watcher see the loaded steps.
            await nextTick();
        } finally {
            suspendedOutputRefreshes -= 1;
        }
    }

    function buildStepModule(stepId: number) {
        return queue.enqueue(() => rebuildStepModule(stepId), {}, stepId);
    }

    /** Rebuilds a step's module, from its pending tool form values if any, otherwise its outputs only. */
    async function rebuildStepModule(stepId: number) {
        const formData = pendingFormData.get(stepId);
        pendingFormData.delete(stepId);
        if (formData) {
            await applyFormData(stepId, formData);
        } else {
            await refreshOutputs(stepId);
        }
    }

    async function applyFormData(stepId: number, formData: object) {
        const payload = formDataPayload(stepStore.getStep(stepId), formData);
        const data = await getModule(payload, stepId, stateStore.setLoadingState);
        stepActions.updateStep(stepId, {
            content_id: data.content_id,
            inputs: data.inputs,
            outputs: data.outputs,
            outputs_depend_on_connections: data.outputs_depend_on_connections,
            config_form: data.config_form,
            tool_state: data.tool_state,
            tool_version: data.tool_version,
            errors: data.errors,
        });
    }

    async function refreshOutputs(stepId: number) {
        const step = stepStore.getStep(stepId);
        const payload = step && refreshOutputsPayload(step);
        if (!payload) {
            return;
        }
        const data = await getModule(payload, stepId, stateStore.setLoadingState);
        const current = stepStore.getStep(stepId);
        if (!current) {
            return;
        }
        if (
            JSON.stringify(current.tool_state) !== JSON.stringify(step.tool_state) ||
            connectedInputsKey(current) !== connectedInputsKey(step)
        ) {
            // The step changed outside the queue (e.g. undo of a form edit) while its outputs were
            // computed; refresh them again from what it is now.
            buildStepModule(stepId).catch(() => undefined);
            return;
        }
        // The outputs follow from the step's state and connections, which undo-redo tracks. An output
        // that goes away keeps its connections and workflow outputs, which the editor shows as invalid.
        if (JSON.stringify(current.outputs) !== JSON.stringify(data.outputs)) {
            stepStore.updateStep({ ...current, outputs: data.outputs });
        }
    }

    /**
     * The connected inputs of each tool step whose outputs depend on its connections, by step id, as
     * a string, so that only a change of them triggers the watcher below. Other tool steps map to null.
     */
    const refreshableStepsConnectedInputs = computed(() => {
        const connectedInputs: Record<string, string | null> = {};
        Object.values(stepStore.steps).forEach((step) => {
            if (step.type === "tool") {
                connectedInputs[step.id] = step.outputs_depend_on_connections ? connectedInputsKey(step) : null;
            }
        });
        return JSON.stringify(connectedInputs);
    });

    // A tool step's outputs may depend on which of its inputs are connected (an output filter can
    // read an optional dataset input), so refresh them when a connection to the step is added or
    // removed, however that happens: by the user, by undo-redo or by removing another step. Also
    // refresh steps added with such outputs, e.g. by duplicating a selection, which drops the links
    // to steps outside it but keeps the outputs computed with them. A step inserted from the tool
    // panel is added before its module says whether its outputs depend on its connections, and the
    // module computes them without connections.
    watch(refreshableStepsConnectedInputs, (current, previous) => {
        if (loadingWorkflow.value || suspendedOutputRefreshes > 0) {
            return;
        }
        const before: Record<string, string | null> = JSON.parse(previous);
        Object.entries(JSON.parse(current) as Record<string, string | null>).forEach(([stepId, connectedInputs]) => {
            // A step not in `before` is new; one that was null there just learnt its outputs depend
            // on its connections, from a module computed with them.
            const changed = before[stepId] !== null && before[stepId] !== connectedInputs;
            if (connectedInputs !== null && changed) {
                // A failed refresh shows on the step through its loading state.
                buildStepModule(Number(stepId)).catch(() => undefined);
            }
        });
    });

    return { setFormData, discardPendingFormData, withoutOutputRefreshes };
}
