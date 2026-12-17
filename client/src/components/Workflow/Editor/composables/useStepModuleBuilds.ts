import type { useStepActions } from "@/components/Workflow/Editor/Actions/stepActions";
import { getModule } from "@/components/Workflow/Editor/modules/services";
import type { WorkflowStateStore } from "@/stores/workflowEditorStateStore";
import { LastQueue } from "@/utils/lastQueue";

/**
 * Rebuilds the modules of the editor's steps with build_module, from the tool form values the
 * user enters. Each step has its own queue, in which a newer edit replaces one not sent yet.
 */
export function useStepModuleBuilds(stateStore: WorkflowStateStore, stepActions: ReturnType<typeof useStepActions>) {
    const queue = new LastQueue();

    /** Rebuilds a step's module from the tool form values `formData`. */
    function setFormData(stepId: number, formData: object) {
        return queue
            .enqueue(() => getModule(formData, stepId, stateStore.setLoadingState), {}, stepId)
            .then((data) => {
                // Superseded edits resolve without module data.
                if (data === undefined) {
                    return;
                }
                stepActions.updateStep(stepId, {
                    content_id: data.content_id,
                    inputs: data.inputs,
                    outputs: data.outputs,
                    config_form: data.config_form,
                    tool_state: data.tool_state,
                    tool_version: data.tool_version,
                    errors: data.errors,
                });
            });
    }

    return { setFormData };
}
