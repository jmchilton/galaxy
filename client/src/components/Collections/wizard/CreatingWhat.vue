<script setup lang="ts">
import { BCardGroup } from "bootstrap-vue";

import type { RulesCreatingWhat } from "./types";

import SelectableCard from "@/components/Common/SelectableCard.vue";

interface Props {
    creatingWhat: RulesCreatingWhat;
}

const emit = defineEmits(["onChange"]);

defineProps<Props>();
</script>

<template>
    <BCardGroup deck>
        <SelectableCard
            title="Datasets"
            data-creating-what="datasets"
            class="wizard-selection-card"
            :selected="creatingWhat === 'datasets'"
            @select="emit('onChange', 'datasets')">
            <div>
                This option lets you import any number of individual Galaxy datasets. These will be unique items in your
                Galaxy history.
            </div>
        </SelectableCard>
        <SelectableCard
            title="Collections"
            data-creating-what="collections"
            class="wizard-selection-card"
            :selected="creatingWhat === 'collections'"
            @select="emit('onChange', 'collections')">
            <div>This option lets you create or more Galaxy dataset collections.</div>
        </SelectableCard>
    </BCardGroup>
</template>
