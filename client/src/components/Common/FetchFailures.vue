<script setup lang="ts">
import { computed } from "vue";

import type { FailedFetch } from "@/composables/fetch";

const MAX_LISTED = 10;

interface Props {
    failedFetch: FailedFetch;
}

const props = defineProps<Props>();

const listed = computed(() => props.failedFetch.failures.slice(0, MAX_LISTED));
const unlistedCount = computed(() => props.failedFetch.failures.length - listed.value.length);
</script>

<template>
    <div data-description="fetch failures">
        <div v-if="listed.length === 0" class="reason">
            <!-- If there may be data, the import can't be checked. It didn't necessarily fail. -->
            {{ failedFetch.mayHaveData ? failedFetch.reason : `Error importing data: ${failedFetch.reason}` }}
        </div>
        <template v-else>
            <p v-if="failedFetch.mayHaveData">
                Some of the data could not be imported. The rest is in your history.
                <slot name="retry-hint" />
            </p>
            <p v-else>The data could not be imported.</p>
            <ul class="mb-0">
                <li
                    v-for="(failure, index) in listed"
                    :key="index"
                    data-description="fetch failure"
                    :data-hid="failure.hid">
                    <strong>{{ failure.hid }}: {{ failure.name }}</strong>
                    <div class="reason">{{ failure.reason }}</div>
                </li>
                <li v-if="unlistedCount > 0">and {{ unlistedCount }} more, shown in red in your history</li>
            </ul>
        </template>
    </div>
</template>

<style scoped>
/* Some forms hide the bullets of their lists. */
ul > li {
    list-style: disc;
}
.reason {
    overflow-wrap: anywhere;
    white-space: pre-line;
}
</style>
