<script setup lang="ts">
import { BCard, BCardTitle } from "bootstrap-vue";

import { useUid } from "@/composables/utils/uid";
import { composedPartialPath, isClickable } from "@/utils/dom";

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

const descriptionId = useUid("selectable-card-description-");

function onCardClick(event: MouseEvent) {
    // Links in the card keep their own clicks.
    if (!composedPartialPath(event).some((target) => isClickable(target as Element))) {
        emit("select");
    }
}
</script>

<template>
    <BCard
        class="selectable-card"
        :border-variant="selected === false ? 'default' : 'primary'"
        :header="titleInHeader ? title : undefined"
        :header-bg-variant="selected ? 'primary' : 'default'"
        :header-text-variant="selected ? 'white' : 'default'"
        @click="onCardClick">
        <!-- Beside the content, because a button must not contain the card's links. The mouse passes through it.
             aria-pressed is a string, because an element in a BCard loses an attribute that is false. -->
        <button
            type="button"
            class="selectable-card-button"
            :aria-label="title"
            :aria-describedby="descriptionId"
            :aria-pressed="selected?.toString()"
            @click.stop="emit('select')" />
        <BCardTitle v-if="!titleInHeader" :class="titleClass">
            <b>{{ title }}</b>
        </BCardTitle>
        <div :id="descriptionId">
            <slot />
        </div>
    </BCard>
</template>

<style scoped lang="scss">
.selectable-card {
    cursor: pointer;

    // On the card, because the button lies inside its border.
    &:has(.selectable-card-button:focus-visible) {
        outline: 2px solid var(--color-ring);
        outline-offset: 2px;
    }
}

.selectable-card-button {
    position: absolute;
    inset: 0;
    padding: 0;
    border: none;
    background: transparent;
    pointer-events: none;
    outline: none;
}
</style>
