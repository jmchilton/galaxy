<script setup lang="ts">
import { ref } from "vue";

import type { WhichListBuilder } from "./types";

import GButton from "@/components/BaseComponents/GButton.vue";
import CollectionTypeCards from "@/components/Collections/common/CollectionTypeCards.vue";
import SelectableCard from "@/components/Common/SelectableCard.vue";

interface Props {
    value: WhichListBuilder;
    initialAdvanced: boolean;
}

const emit = defineEmits(["onChange"]);

const props = defineProps<Props>();

const advanced = ref(props.initialAdvanced);

function toggleAdvanced() {
    advanced.value = !advanced.value;
}
</script>

<template>
    <div class="w-100">
        <CollectionTypeCards
            :value="value"
            :types="['list', 'list:paired']"
            context="builder"
            hide-type
            @select="emit('onChange', $event)">
            <template v-slot:extra>
                <SelectableCard
                    data-which-builder="rules"
                    class="wizard-selection-card"
                    :selected="value === 'rules'"
                    title="Rule Builder"
                    title-class="h-sm mb-1"
                    role="button"
                    tabindex="0"
                    @select="emit('onChange', 'rules')"
                    @keydown.enter="emit('onChange', 'rules')"
                    @keydown.space.prevent="emit('onChange', 'rules')">
                    <div class="mt-3">
                        The rule builder allows building arbitrarily nested collections of data with reproducible
                        metadata parsing and other advanced features.
                    </div>
                </SelectableCard>
            </template>
        </CollectionTypeCards>
        <div v-if="!advanced" class="m-3">
            <GButton color="blue" @click="toggleAdvanced">Advanced Options</GButton>
        </div>
        <CollectionTypeCards
            v-else
            class="mt-3"
            :value="value"
            :types="['list:paired_or_unpaired', 'list:list', 'list:list:paired']"
            context="builder"
            hide-type
            @select="emit('onChange', $event)" />
    </div>
</template>
