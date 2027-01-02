<script setup lang="ts">
import { computed } from "vue";

import GAlert from "@/components/BaseComponents/GAlert.vue";

interface Props {
    /** The headers of the columns, as in the workbook. */
    columnTitles: string[];
}

const props = defineProps<Props>();

// Also the key of the alert, so that it comes back after it was dismissed when another workbook is uploaded.
const titles = computed(() => props.columnTitles.join(", "));
</script>

<template>
    <GAlert
        v-if="columnTitles.length > 0"
        :key="titles"
        variant="info"
        dismissible
        show
        data-description="ignored workbook columns">
        Galaxy doesn't use these columns of the workbook: {{ titles }}. Download the workbook template to see which
        names it reads.
    </GAlert>
</template>
