<script setup lang="ts">
import { BAlert, BLink } from "bootstrap-vue";
import { computed, onMounted, ref, watch } from "vue";
import { RouterLink } from "vue-router";
import { useRouter } from "vue-router/composables";

import { canMutateHistory } from "@/api";
import type { WorkflowInvocationRequestInputs } from "@/api/invocations";
import { getWorkflowInfo } from "@/api/workflows";
import type { ValueOrigin } from "@/components/Form/Elements/FormData/types";
import { copyWorkflow } from "@/components/Workflow/workflows.services";
import { Toast } from "@/composables/toast";
import { useWorkflowInstance } from "@/composables/useWorkflowInstance";
import { useHistoryItemsStore } from "@/stores/historyItemsStore";
import { useHistoryStore } from "@/stores/historyStore";
import { useUserStore } from "@/stores/userStore";
import { errorMessageAsString } from "@/utils/simple-error";

import { pinChosenItems } from "./chosenItems";
import { isDataStep, WorkflowRunModel } from "./model";
import { getRunData } from "./services";
import { type InputValues, setEnteredValues, setRequestedValues } from "./startValues";

import LoadingSpan from "@/components/LoadingSpan.vue";
import WorkflowRunForm from "@/components/Workflow/Run/WorkflowRunForm.vue";
import WorkflowRunFormSimple from "@/components/Workflow/Run/WorkflowRunFormSimple.vue";
import WorkflowRunSuccess from "@/components/Workflow/Run/WorkflowRunSuccess.vue";

const historyStore = useHistoryStore();
const historyItemsStore = useHistoryItemsStore();
const userStore = useUserStore();
const router = useRouter();

interface Props {
    workflowId: string;
    version?: string;
    preferSimpleForm?: boolean;
    simpleFormTargetHistory?: string;
    simpleFormUseJobCache?: boolean;
    requestState?: WorkflowInvocationRequestInputs;
    instance?: boolean;
    isRerun?: boolean;
    landingUuid?: string;
}

const props = withDefaults(defineProps<Props>(), {
    version: undefined,
    preferSimpleForm: false,
    simpleFormTargetHistory: "current",
    simpleFormUseJobCache: false,
    requestState: undefined,
    instance: false,
    isRerun: false,
    landingUuid: undefined,
});

const loading = ref(true);
const hasUpgradeMessages = ref(false);
const hasStepVersionChanges = ref(false);
const invocations = ref([]);
const simpleForm = ref(false);
const disableSimpleForm = ref(false);
const disableSimpleFormReason = ref<
    "hasReplacementParameters" | "hasDisconnectedInputs" | "hasWorkflowResourceParameters" | undefined
>(undefined);
const submissionError = ref("");
const workflowError = ref("");
const workflowName = ref("");
const workflowModel: any = ref(null);
const owner = ref<string>();

const currentHistoryId = computed(() => historyStore.currentHistoryId);
const editorLink = computed(() => {
    const queryArgs = {
        [props.instance ? "workflow_id" : "id"]: props.workflowId,
        ...(props.version && { version: props.version }),
    };
    return router.resolve({ path: "/workflows/edit", query: queryArgs }).href;
});
const historyStatusKey = computed(() => `${currentHistoryId.value}_${lastUpdateTime.value}`);
const isOwner = computed(() => userStore.matchesCurrentUsername(owner.value));
const lastUpdateTime = computed(() => historyItemsStore.lastUpdateTime);
const canRunOnHistory = computed(() => {
    if (!currentHistoryId.value) {
        return false;
    }
    const history = historyStore.getHistoryById(currentHistoryId.value);
    return (history && canMutateHistory(history)) ?? false;
});

if (props.instance) {
    const { workflow } = useWorkflowInstance(props.workflowId);
    watch(workflow, () => {
        if (workflow.value) {
            workflowName.value = workflow.value?.name;
            owner.value = workflow.value?.owner;
        }
    });
}

function handleInvocations(incomingInvocations: any) {
    if (incomingInvocations.length === 1) {
        router.push(`/workflows/invocations/${incomingInvocations[0].id}?success=true`);
    } else {
        invocations.value = incomingInvocations;
        // make sure any new histories are added to historyStore
        invocations.value.forEach((invocation: any) => {
            historyStore.getHistoryById(invocation.history_id);
        });
    }
}

function handleSubmissionError(error: string) {
    submissionError.value = errorMessageAsString(error);
}

/** What the form holds, once it is shown */
let inputValues: InputValues = {};

/** Where the values of the data inputs come from, by step index */
const valueOrigins: Record<string, ValueOrigin> = {};

function onInputValues(values: InputValues) {
    inputValues = values;
}

function onValueOrigin(stepIndex: string, origin: ValueOrigin) {
    valueOrigins[stepIndex] = origin;
}

/** The data inputs of a model with the items that the form has, or will start with */
function getChosenItems(model: WorkflowRunModel) {
    return model.steps.filter(isDataStep).map(({ step_index, inputs: [input] }: any) => {
        return { input, value: step_index in inputValues ? inputValues[step_index] : input.value };
    });
}

let startedLoads = 0;
let shownLoad = 0;

async function loadRun() {
    const load = ++startedLoads;
    try {
        const runData = await getRunData(props.workflowId, props.version || undefined, props.instance);
        const incomingModel = new WorkflowRunModel(runData);
        if (props.requestState) {
            setRequestedValues(incomingModel, props.requestState, props.isRerun);
        }
        const isLookedUp = await pinChosenItems(incomingModel.historyId, () => getChosenItems(incomingModel));
        if (load < shownLoad) {
            return;
        }
        if (!isLookedUp && workflowModel.value?.historyId === incomingModel.historyId) {
            // The new options would cost a choice. Stay with the present ones until the next change.
            return;
        }
        shownLoad = load;

        simpleForm.value = props.preferSimpleForm;

        if (simpleForm.value) {
            // These only work with PJA - the API doesn't evaluate them at
            // all outside that context currently. The main workflow form renders
            // these dynamically and takes care of all the validation and setup details
            // on the frontend. If these are implemented on the backend at some
            // point this restriction can be lifted.
            if (incomingModel.hasReplacementParametersInToolForm) {
                simpleForm.value = false;
                disableSimpleForm.value = true;
                disableSimpleFormReason.value = "hasReplacementParameters";
            }
            // If there are required parameters in a tool form (a disconnected runtime
            // input), we have to render the tool form steps and cannot use the
            // simplified tool form.
            if (incomingModel.hasOpenToolSteps) {
                simpleForm.value = false;
                disableSimpleForm.value = true;
                disableSimpleFormReason.value = "hasDisconnectedInputs";
            }
            // Just render the whole form for resource request parameters (kind of
            // niche - I'm not sure anyone is using these currently anyway).
            if (incomingModel.hasWorkflowResourceParameters) {
                simpleForm.value = false;
                disableSimpleForm.value = true;
                disableSimpleFormReason.value = "hasWorkflowResourceParameters";
            }
        }

        hasUpgradeMessages.value = incomingModel.hasUpgradeMessages;
        hasStepVersionChanges.value = incomingModel.hasStepVersionChanges;
        workflowName.value = incomingModel.name;
        workflowModel.value = incomingModel;
        owner.value = incomingModel.runData.owner;
        loading.value = false;
    } catch (e) {
        const errMessage = errorMessageAsString(e);
        if (errMessage === "Workflow step has upgrade messages") {
            hasUpgradeMessages.value = true;
            if (!props.instance) {
                try {
                    const storedWorkflow = await getWorkflowInfo(props.workflowId);
                    owner.value = storedWorkflow.owner;
                    workflowName.value = storedWorkflow.name;
                } catch {
                    // just show original error
                    workflowError.value = errMessage;
                }
            }
        } else {
            workflowError.value = errMessage;
        }
        loading.value = false;
    }
}

async function onImport() {
    const response = await copyWorkflow(props.workflowId, owner.value, props.version);
    router.push(`/workflows/edit?id=${response.id}`);
}

const advancedForm = ref(false);
const fromVariant = computed<"simple" | "advanced">(() => {
    if (advancedForm.value) {
        return "advanced";
    } else if (simpleForm.value) {
        return "simple";
    } else {
        return "advanced";
    }
});

/** Opens the other form with what the user has entered in this one */
async function switchForm(advanced: boolean) {
    let model: WorkflowRunModel;
    do {
        // The form can be loaded again during the lookup.
        model = workflowModel.value;
        if (!(await pinChosenItems(model.historyId, () => getChosenItems(model)))) {
            Toast.error("The chosen items couldn't be looked up in the history. Please try again.", "Form not changed");
            return;
        }
    } while (model !== workflowModel.value);
    setEnteredValues(model, inputValues, valueOrigins);
    advancedForm.value = advanced;
}

onMounted(() => {
    loadRun();
});

watch(
    () => historyStatusKey.value,
    () => {
        if (invocations.value.length === 0) {
            loadRun();
        }
    },
);

defineExpose({
    loading,
    simpleForm,
    submissionError,
    handleSubmissionError,
    workflowError,
    workflowModel,
});
</script>

<template>
    <span>
        <BAlert v-if="workflowError" variant="danger" show>
            <h2 class="h-text">Workflow cannot be executed. Please resolve the following issue:</h2>
            {{ workflowError }}
        </BAlert>
        <span v-else>
            <BAlert v-if="loading" variant="info" show>
                <LoadingSpan message="Loading workflow run data" />
            </BAlert>
            <WorkflowRunSuccess
                v-else-if="invocations.length > 0"
                :invocations="invocations"
                :workflow-name="workflowName" />
            <div v-else class="h-100">
                <BAlert
                    v-if="hasUpgradeMessages || hasStepVersionChanges"
                    class="mb-4"
                    variant="warning"
                    show
                    data-description="workflow run warning">
                    <span>
                        The <b>`{{ workflowName }}`</b> workflow may contain tools which have changed since it was last
                        saved or some other problems have been detected. Please
                    </span>
                    <RouterLink v-if="isOwner" :to="editorLink">click here to edit and review the issues</RouterLink>
                    <BLink v-else @click="onImport">click here to import the workflow and review the issues</BLink>
                    <span>before running this workflow.</span>
                </BAlert>
                <div v-else class="h-100">
                    <BAlert
                        v-if="submissionError"
                        class="mb-4"
                        variant="danger"
                        data-description="workflow run error"
                        show>
                        Workflow submission failed: {{ submissionError }}
                    </BAlert>
                    <WorkflowRunFormSimple
                        v-if="fromVariant === 'simple'"
                        :model="workflowModel"
                        :target-history="simpleFormTargetHistory"
                        :use-job-cache="simpleFormUseJobCache"
                        :can-mutate-current-history="canRunOnHistory"
                        :request-state="requestState"
                        :is-rerun="props.isRerun"
                        :landing-uuid="props.landingUuid"
                        @submissionSuccess="handleInvocations"
                        @submissionError="handleSubmissionError"
                        @update:inputValues="onInputValues"
                        @value-origin="onValueOrigin"
                        @showAdvanced="switchForm(true)" />
                    <WorkflowRunForm
                        v-else
                        :model="workflowModel"
                        :can-mutate-current-history="canRunOnHistory"
                        :disable-simple-form="disableSimpleForm"
                        :disable-simple-form-reason="disableSimpleFormReason"
                        @submissionSuccess="handleInvocations"
                        @submissionError="handleSubmissionError"
                        @update:inputValues="onInputValues"
                        @value-origin="onValueOrigin"
                        @showSimple="switchForm(false)" />
                </div>
            </div>
        </span>
    </span>
</template>
