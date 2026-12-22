<script setup lang="ts">
import { useCompactViewport } from "@/composables/useCompactViewport";
import localize from "@/utils/localization";

defineProps<{
    /** The label, and the accessible name on every viewport. */
    label: string;
    /** Shown instead on a compact viewport, where the context already says the rest. */
    shortLabel: string;
}>();

const { isCompact } = useCompactViewport();
</script>

<template>
    <span v-if="isCompact">
        <span aria-hidden="true">{{ localize(shortLabel) }}</span>
        <span class="sr-only">{{ localize(label) }}</span>
    </span>
    <span v-else>{{ localize(label) }}</span>
</template>
