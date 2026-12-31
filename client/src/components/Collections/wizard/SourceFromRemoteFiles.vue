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
        title="Remote Files"
        data-import-source-from="remote_files"
        class="wizard-selection-card"
        :selected="selected"
        @select="emit('select', 'remote_files')">
        <div v-if="forWhat === 'rule_builder'">
            This option lets you select a folder of file URIs from Galaxy's configured "remote file" repositories.
        </div>
        <div v-else>Select a folder of file URIs from Galaxy's configured "remote file" repositories.</div>
    </SelectableCard>
</template>
