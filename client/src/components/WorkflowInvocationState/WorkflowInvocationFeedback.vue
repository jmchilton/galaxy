<script setup lang="ts">
import { computed, watch } from "vue";

import { GalaxyApi } from "@/api";
import type { InvocationMessage, StepJobSummary, WorkflowInvocationElementView } from "@/api/invocations";
import type { WorkflowStepTyped } from "@/api/workflows";
import { useInvocationGraph } from "@/composables/useInvocationGraph";
import { useWorkflowInstance } from "@/composables/useWorkflowInstance";
import { useInvocationStore } from "@/stores/invocationStore";
import { errorMessageAsString } from "@/utils/simple-error";

import { isWorkflowInput } from "../Workflow/constants";
import { failedSubworkflowStep } from "./failedSubworkflowStep";
import { errorCount, isTerminal } from "./util";

import EmailReportForm from "../Common/EmailReportForm.vue";
import InvocationMessageView from "./InvocationMessage.vue";
import WorkflowInvocationStep from "./WorkflowInvocationStep.vue";

const props = defineProps<{
    invocationId: string;
    stepsJobsSummary: StepJobSummary[];
    invocation: WorkflowInvocationElementView;
    invocationMessages: InvocationMessage[];
}>();

const invocationStore = useInvocationStore();

// `stepsJobsSummary` doesn't say which jobs a subworkflow step ran, so read them from the subworkflow's own invocation.
// Its summary may already be in the store, but from when jobs were still running.
for (const { subworkflow_invocation_id } of props.invocation.steps) {
    if (subworkflow_invocation_id) {
        invocationStore.fetchInvocationJobsSummaryForId({ id: subworkflow_invocation_id });
    }
}

const { workflow } = useWorkflowInstance(props.invocation.workflow_id);

const { steps, loadInvocationGraph } = useInvocationGraph(
    computed(() => props.invocation),
    computed(() => props.stepsJobsSummary),
    computed(() => workflow.value?.id),
    computed(() => workflow.value?.version),
);

watch(
    () => workflow.value?.id,
    (newVal) => {
        if (newVal) {
            loadInvocationGraph(false);
        }
    },
    { immediate: true },
);

// The user may resume or cancel paused jobs while the tab is open. The page around it then polls for new job states.
watch(
    () => props.stepsJobsSummary,
    () => {
        if (workflow.value) {
            loadInvocationGraph(false);
        }
    },
);

/** The states of all jobs in the run, including those in subworkflows, as text to notice when they change */
const jobStates = computed(() =>
    JSON.stringify(invocationStore.getInvocationJobsSummaryById(props.invocation.id)?.states),
);

watch(jobStates, () => {
    for (const { subworkflow_invocation_id } of props.invocation.steps) {
        if (subworkflow_invocation_id) {
            const summary = invocationStore.getInvocationJobsSummaryById(subworkflow_invocation_id);
            // Subworkflows whose jobs are all done don't need another request
            if (summary && !isTerminal(summary)) {
                invocationStore.fetchInvocationJobsSummaryForId({ id: subworkflow_invocation_id });
            }
        }
    }
});

const stepsWithErrors = computed(() => {
    if (steps.value) {
        return Object.entries(steps.value)
            .filter(([index, step]) => {
                if (step.type === "subworkflow") {
                    const subworkflowSummary = subworkflowJobsSummary(Number(index));
                    return subworkflowSummary !== null && errorCount(subworkflowSummary) > 0;
                }
                if (!isWorkflowInput(step.type)) {
                    const invocationStep = findInvocationStep(Number(index));
                    let invocationStepSummary: StepJobSummary | undefined;
                    if (invocationStep) {
                        invocationStepSummary = props.stepsJobsSummary.find((stepJobSummary: StepJobSummary) => {
                            if (stepJobSummary.model === "ImplicitCollectionJobs") {
                                return stepJobSummary.id === invocationStep.implicit_collection_jobs_id;
                            } else {
                                return stepJobSummary.id === invocationStep.job_id;
                            }
                        });
                    }
                    if (invocationStepSummary) {
                        return errorCount(invocationStepSummary) > 0;
                    }
                }
                return false;
            })
            .map(([_, step]) => step as unknown as WorkflowStepTyped);
    }
    return [];
});

/** Steps that never started have no invocation step, so don't look them up by position */
function findInvocationStep(stepId: number) {
    return props.invocation.steps.find((step) => step.order_index === stepId);
}

/** The summary of all jobs inside a subworkflow step, once loaded */
function subworkflowJobsSummary(stepId: number) {
    const subworkflowInvocationId = findInvocationStep(stepId)?.subworkflow_invocation_id;
    return subworkflowInvocationId ? invocationStore.getInvocationJobsSummaryById(subworkflowInvocationId) : null;
}

function graphStepWithErrors(stepId: number) {
    const graphStep = steps.value[stepId];
    const subworkflowSummary = subworkflowJobsSummary(stepId);
    return graphStep && subworkflowSummary ? failedSubworkflowStep(graphStep, subworkflowSummary) : graphStep;
}

async function submit(message: string): Promise<string[][] | undefined> {
    const { error } = await GalaxyApi().POST("/api/invocations/{invocation_id}/error", {
        params: {
            path: { invocation_id: props.invocation.id },
        },
        body: {
            invocation_id: props.invocation.id,
            message: message,
            // Not including the "email" key here, the backend endpoint will automatically use the current user's email.
        },
    });

    if (error) {
        // just pass the error message to the child component which already handles that
        return [[errorMessageAsString(error), "danger"]];
    }

    return [["Your email has been sent successfully. Thank you for your report.", "success"]];
}
</script>

<template>
    <div>
        <h3 class="h-lg mt-2">Debug Workflow Run</h3>

        <p>
            <span v-localize>
                You can use the following information to troubleshoot any issues, and then report any concerns via the
                form below.
            </span>
        </p>

        <div v-if="props.invocationMessages.length">
            <h4 class="mb-3 h-md">Invocation Messages</h4>

            <p>
                <span v-localize>
                    The workflow invocation produced the following message{{
                        props.invocationMessages.length > 1 ? "s" : ""
                    }}:
                </span>
            </p>

            <InvocationMessageView
                v-for="message in props.invocationMessages"
                :key="message.reason"
                :invocation-message="message"
                :invocation="props.invocation" />
        </div>

        <div v-if="steps && stepsWithErrors.length">
            <h4 class="mb-3 h-md">Steps with Errors</h4>

            <p>
                <span v-localize>
                    The following step{{ stepsWithErrors.length > 1 ? "s have" : " has" }} at least one failed or
                    deleted job. You can review {{ stepsWithErrors.length > 1 ? "each step" : "the step" }} for details.
                </span>
            </p>

            <div v-for="step in stepsWithErrors" :key="step.id">
                <WorkflowInvocationStep
                    :data-index="step.id"
                    :invocation="props.invocation"
                    :workflow-step="step"
                    :graph-step="graphStepWithErrors(step.id)"
                    :expanded="undefined" />
            </div>
        </div>

        <EmailReportForm class="mt-3" require-login :submit="submit" />
    </div>
</template>
