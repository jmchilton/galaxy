<script setup lang="ts">
import { BCard, BCardTitle } from "bootstrap-vue";

withDefaults(
    defineProps<{
        title: string;
        /** Whether this is the current choice; leave unset for a card that isn't one of several choices. */
        selected?: boolean;
        titleClass?: string;
        /** Show the title in a card header, filled while selected, instead of in the body. */
        titleInHeader?: boolean;
    }>(),
    {
        selected: undefined,
        titleClass: undefined,
    },
);

const emit = defineEmits<{
    (e: "select"): void;
}>();
</script>

<template>
    <BCard
        class="selectable-card"
        :border-variant="selected === false ? 'default' : 'primary'"
        :header="titleInHeader ? title : undefined"
        :header-bg-variant="selected ? 'primary' : 'default'"
        :header-text-variant="selected ? 'white' : 'default'"
        @click="emit('select')">
        <BCardTitle v-if="!titleInHeader" :class="titleClass">
            <b>{{ title }}</b>
        </BCardTitle>
        <slot />
    </BCard>
</template>

<style scoped lang="scss">
.selectable-card {
    cursor: pointer;
}
</style>
