<script setup lang="ts">
/**
 * One badge of the tool security pages: a finding severity, a rule's disposition, a patch state or a review status.
 */
import { computed } from "vue";

import GBadge from "@/components/BaseComponents/GBadge.vue";

type BadgeType = "severity" | "disposition" | "patch" | "status";
type Variant = "danger" | "warning" | "info" | "success" | "secondary" | "dark";

const props = defineProps<{
    type: BadgeType;
    value: string;
}>();

const VARIANTS: Record<BadgeType, Record<string, Variant>> = {
    severity: { critical: "dark", high: "danger", medium: "warning", low: "info", info: "secondary" },
    disposition: { refused: "danger", would_refuse: "warning", below_threshold: "secondary" },
    patch: {
        applied: "success",
        already_applied: "info",
        mismatch: "danger",
        exposed: "danger",
        advisory: "warning",
        shadowed: "secondary",
        skipped: "secondary",
    },
    status: { reviewed: "success", not_reviewed: "secondary", review_failed: "warning", excluded: "info" },
};

const variant = computed(() => VARIANTS[props.type][props.value] ?? "secondary");
const label = computed(() => props.value.replace(/_/g, " "));
</script>

<template>
    <GBadge :variant="variant" :data-badge-type="props.type" :data-badge-value="props.value">{{ label }}</GBadge>
</template>
