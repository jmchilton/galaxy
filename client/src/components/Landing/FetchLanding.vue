<script setup lang="ts">
import { faUpload } from "@fortawesome/free-solid-svg-icons";
import { storeToRefs } from "pinia";
import { computed, ref } from "vue";

import type { FetchTargets } from "@/api/tools";
import { useFetchJobMonitor } from "@/composables/fetch";
import { useHistoryStore } from "@/stores/historyStore";

import FetchGrids from "./FetchGrids.vue";
import GAlert from "@/components/BaseComponents/GAlert.vue";
import GButtonGroup from "@/components/BaseComponents/GButtonGroup.vue";
import ButtonSpinner from "@/components/Common/ButtonSpinner.vue";
import FetchFailures from "@/components/Common/FetchFailures.vue";
import FormCardSticky from "@/components/Form/FormCardSticky.vue";
import LoadingSpan from "@/components/LoadingSpan.vue";

const { currentHistoryId } = storeToRefs(useHistoryStore());

interface Props {
    targets: FetchTargets;
    landingUuid?: string;
}

const props = defineProps<Props>();
const fetchGrids = ref();
const errorText = ref<string | null>(null);
const description = "(review data to be imported)";
const title = "Import Data";
const runTitle = "Import";
const runTooltip = "Begin data import";

interface FetchGridComponent {
    asTargets(): FetchTargets;
}

async function onExecute() {
    const historyId = currentHistoryId.value;
    if (!historyId) {
        console.log("Logic error - no current history ID set, cannot execute fetch job.");
        return;
    }
    const component = fetchGrids.value as FetchGridComponent;
    const request = component.asTargets();
    fetchAndWatch({
        targets: request,
        history_id: historyId,
        landing_uuid: props.landingUuid,
    });
}

const { fetchAndWatch, fetchState } = useFetchJobMonitor();

/** Some or all of the data is or may be in the history, so importing again could duplicate it. */
const mayHaveData = computed(
    () =>
        fetchState.value.status === "imported" ||
        (fetchState.value.status === "failed" && fetchState.value.mayHaveData),
);
</script>

<template>
    <FormCardSticky
        :error-message="errorText || ''"
        :description="description"
        :name="title"
        :icon="faUpload"
        :version="undefined">
        <template v-slot:buttons>
            <GButtonGroup class="tool-card-buttons">
                <ButtonSpinner
                    id="execute"
                    class="text-nowrap"
                    :title="runTitle"
                    :disabled="!currentHistoryId || mayHaveData"
                    size="small"
                    :wait="fetchState.status === 'waiting'"
                    :tooltip="runTooltip"
                    @onClick="onExecute" />
            </GButtonGroup>
        </template>
        <template v-slot>
            <LoadingSpan v-if="!currentHistoryId" />
            <template v-else>
                <GAlert
                    v-if="fetchState.status === 'imported'"
                    variant="success"
                    show
                    data-description="fetch landing success">
                    Data imported successfully.
                </GAlert>
                <GAlert
                    v-else-if="fetchState.status === 'failed'"
                    :variant="fetchState.mayHaveData ? 'warning' : 'danger'"
                    show>
                    <FetchFailures :failed-fetch="fetchState" />
                </GAlert>
                <GAlert v-else-if="fetchState.status === 'waiting'" variant="info" show>
                    <LoadingSpan message="Importing data" />
                    <div v-if="fetchState.warning">{{ fetchState.warning }}</div>
                </GAlert>
                <!-- Kept while importing, so that changes to the data are still there if it fails. -->
                <FetchGrids
                    v-show="fetchState.status !== 'waiting' && !mayHaveData"
                    ref="fetchGrids"
                    :targets="props.targets" />
            </template>
        </template>
    </FormCardSticky>
</template>

<style lang="scss" scoped>
.tool-card-buttons {
    height: 2em;
}
</style>
