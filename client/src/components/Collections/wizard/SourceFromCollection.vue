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
            <!-- TODO: replace collection with an english expression -->
            Fill in sample sheet data from an existing collection.
        </div>
    </SelectableCard>
</template>
