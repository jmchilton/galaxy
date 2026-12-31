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
        title="Dataset As Table"
        data-import-source-from="dataset_as_table"
        class="wizard-selection-card"
        :selected="selected"
        @select="emit('select', 'dataset_as_table')">
        <div v-if="forWhat === 'rule_builder'">
            This option lets you load a list of URIs or any sort of tabular data that can be transformed into a list of
            URIs to describe the datasets and metadata to import from an existing Galaxy dataset.
        </div>
        <div v-else>Load a list of URIs from an existing Galaxy tabular dataset.</div>
    </SelectableCard>
</template>
