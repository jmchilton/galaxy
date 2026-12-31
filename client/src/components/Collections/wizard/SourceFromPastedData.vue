<script setup lang="ts">
import SelectableCard from "@/components/Common/SelectableCard.vue";

interface Props {
    selected: boolean;
    forWhat?: "rule_builder" | "sample_sheet";
}

withDefaults(defineProps<Props>(), {
    forWhat: "rule_builder",
});

const emit = defineEmits(["select"]);
</script>

<template>
    <SelectableCard
        title="Pasted Table"
        data-import-source-from="pasted_table"
        class="wizard-selection-card"
        :selected="selected"
        @select="emit('select', 'pasted_table')">
        <div v-if="forWhat === 'rule_builder'">
            This option lets you just paste in a list of URLs/URIs or any sort of tabular data that can be transformed
            into a list of URIs to describe the datasets and metadata to import.
        </div>
        <div v-else>Paste in or upload a plain list of URIs/URLs.</div>
    </SelectableCard>
</template>
