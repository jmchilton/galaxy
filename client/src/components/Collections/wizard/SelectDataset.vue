<script setup lang="ts">
import { onMounted, ref, watch } from "vue";

import { getGalaxyInstance } from "@/app";
import { useTableSummary } from "@/components/Collections/tables";
import { errorMessageAsString } from "@/utils/simple-error";
import { urlData } from "@/utils/url";

import JaggedDataAlert from "./JaggedDataAlert.vue";
import GAlert from "@/components/BaseComponents/GAlert.vue";
import SelectableCard from "@/components/Common/SelectableCard.vue";

const emit = defineEmits(["onChange", "onError"]);
const errorMessage = ref<string | undefined>(undefined);
const { rawValue, jaggedDataWarning, table } = useTableSummary();

async function fetchAndHandleData(response: Record) {
    const selectedDatasetId = response.id;
    const historyId = response.history_id;
    try {
        const newSourceContent = await urlData({
            url: `/api/histories/${historyId}/contents/${selectedDatasetId}/display`,
        });
        rawValue.value = newSourceContent as string;
    } catch (error) {
        rawValue.value = "";
        errorMessage.value = errorMessageAsString(error);
    }
}

interface Record {
    id: string;
    history_id: string;
}

function inputDialog() {
    const Galaxy = getGalaxyInstance();
    Galaxy.data.dialog(fetchAndHandleData, {
        multiple: false,
        library: false,
        format: null,
        allowUpload: false,
    });
}

onMounted(() => {
    inputDialog();
});

watch(table, (newValue: string[][]) => {
    emit("onChange", table.value);
});
</script>

<template>
    <SelectableCard title="Select dataset" class="wizard-selection-card" @select="inputDialog">
        <div>
            <GAlert v-if="errorMessage" show variant="danger">{{ errorMessage }}</GAlert>
            <JaggedDataAlert :jagged-data-warning="jaggedDataWarning" />
            Select a history datasets, the contents will be loaded as tabular data and made available to the rule based
            import utility.
        </div>
    </SelectableCard>
</template>
