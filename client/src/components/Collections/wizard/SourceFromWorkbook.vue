<script setup lang="ts">
import type { RulesCreatingWhat } from "./types";

import SelectableCard from "@/components/Common/SelectableCard.vue";

interface Props {
    selected: boolean;
    creatingWhat: RulesCreatingWhat;
}

defineProps<Props>();

const emit = defineEmits(["select"]);
</script>

<template>
    <SelectableCard
        title="External Workbook"
        data-import-source-from="workbook"
        class="wizard-selection-card"
        :selected="selected"
        @select="emit('select', 'workbook')">
        <div>
            Fill in URLs/URIs as well as sample sheet in an external workbook using tools like Excel or Google Sheets.
        </div>
    </SelectableCard>
</template>
