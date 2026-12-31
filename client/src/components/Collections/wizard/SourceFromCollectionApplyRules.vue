<script setup lang="ts">
import SelectableCard from "@/components/Common/SelectableCard.vue";

interface Props {
    selected: boolean;
}

defineProps<Props>();

const emit = defineEmits(["select"]);
</script>

<template>
    <SelectableCard
        title="An Existing Collection"
        data-import-source-from="collection"
        class="wizard-selection-card"
        :selected="selected"
        @select="emit('select', 'collection')">
        <div>
            The "Apply Rules" tool allows you to transform an existing collection using the same set of rules as can be
            used to import new data.
        </div>
    </SelectableCard>
</template>
