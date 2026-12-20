<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";

import {
    fetchToolAssessments,
    fetchToolPatchFile,
    fetchToolSecurityOverview,
    type PatchState,
    type ToolAssessment,
    type ToolPatchFileView,
    toolSecurityDetailRoute,
    type ToolSecurityOverview,
} from "@/api/toolSecurity";
import { errorMessageAsString } from "@/utils/simple-error";

import ToolSecurityBadges from "./ToolSecurityBadges.vue";
import GAlert from "@/components/BaseComponents/GAlert.vue";
import GButton from "@/components/BaseComponents/GButton.vue";
import GLink from "@/components/BaseComponents/GLink.vue";
import GSelect from "@/components/BaseComponents/GSelect.vue";
import GTable from "@/components/Common/GTable.vue";

const props = defineProps<{
    collection?: string | null;
    path?: string | null;
}>();

// Exposed tools and mismatched patches first: a collection's checks find the problem still there, or a patch
// leaves a tool as it was.
const STATE_ORDER = ["exposed", "mismatch", "advisory", "applied", "already_applied", "shadowed", "skipped"];

const overview = ref<ToolSecurityOverview | null>(null);
const tools = ref<ToolAssessment[]>([]);
const loading = ref(true);
const errorMessage = ref<string | null>(null);
const stateFilter = ref<string | null>(null);
const patchFile = ref<ToolPatchFileView | null>(null);
const patchFileError = ref<string | null>(null);
// A review-finding advisory says fixed_in "none" when no version without the findings is known.
const advisoryFixedIn = computed(() => {
    const fixedIn = patchFile.value?.advisory?.fixed_in;
    return fixedIn === "none" ? "no fixed version known" : `fixed in ${fixedIn}`;
});
const showRaw = ref(false);

interface PatchRow {
    tool: ToolAssessment;
    state: PatchState;
}

const rows = computed<PatchRow[]>(() => {
    const all = tools.value.flatMap((tool) => (tool.patches ?? []).map((state) => ({ tool, state })));
    return all
        .filter((row) => !stateFilter.value || row.state.state === stateFilter.value)
        .sort((a, b) => STATE_ORDER.indexOf(a.state.state) - STATE_ORDER.indexOf(b.state.state));
});

const stateOptions = [
    { value: null, text: "Any state" },
    ...STATE_ORDER.map((s) => ({ value: s, text: s.replace(/_/g, " ") })),
];
const collectionFields = [
    { key: "name", label: "Collection" },
    { key: "version", label: "Version" },
    { key: "digest", label: "Digest", formatter: (value: string) => value.slice(0, 12) },
    { key: "path", label: "Path" },
    { key: "patch_files", label: "Patch files" },
    { key: "matched_files", label: "Matched by a loaded tool" },
];
const rowFields = [
    { key: "state", label: "State" },
    { key: "tool", label: "Tool" },
    { key: "kind", label: "Kind" },
    { key: "file", label: "Patch file" },
    { key: "advisory", label: "Advisory" },
    { key: "checks", label: "Checks" },
];

const tool_patches = computed(() => overview.value?.tool_patches);

async function openFile(collection: string, path: string) {
    patchFileError.value = null;
    showRaw.value = false;
    try {
        patchFile.value = await fetchToolPatchFile(collection, path);
    } catch (e) {
        patchFile.value = null;
        patchFileError.value = errorMessageAsString(e);
    }
}

watch(
    () => [props.collection, props.path],
    () => {
        if (props.collection && props.path) {
            openFile(props.collection, props.path);
        }
    },
);

onMounted(async () => {
    try {
        overview.value = await fetchToolSecurityOverview();
        if (overview.value.tool_patches) {
            tools.value = await fetchToolAssessments({ patched: "any" });
        }
        if (props.collection && props.path) {
            await openFile(props.collection, props.path);
        }
    } catch (e) {
        errorMessage.value = errorMessageAsString(e);
    } finally {
        loading.value = false;
    }
});
</script>

<template>
    <section aria-labelledby="tool-patches-heading">
        <h1 id="tool-patches-heading" class="h-lg">Tool Patches</h1>
        <GAlert v-if="errorMessage" variant="danger" show>{{ errorMessage }}</GAlert>
        <GAlert v-if="overview && !tool_patches" variant="info" show data-description="tool-patches-none">
            No tool patch collection is configured (<code>tool_patch_paths</code>).
        </GAlert>
        <div v-if="tool_patches" data-description="tool-patches">
            <p class="text-muted">
                Tool patches are applied to tools when they load. Collections and policy are read at startup: a change
                needs a restart. This page is for administrators only.
            </p>
            <GTable
                id="tool-patches-collections"
                :fields="collectionFields"
                :items="tool_patches.collections"
                compact />
            <p data-description="tool-patches-policy">
                Policy: reproducibility up to <strong>{{ tool_patches.policy.reproducibility }}</strong
                >, dependency changes
                <strong>{{ tool_patches.policy.dependency_changes ? "allowed" : "not allowed" }}</strong
                >; Galaxy release series {{ tool_patches.galaxy_series ?? "not set" }}.
            </p>
            <p data-description="tool-patches-process-counts">
                Patch states this process reported when it patched tools:
                <span v-for="(count, state) in tool_patches.process_state_counts" :key="state" class="mr-2">
                    <ToolSecurityBadges type="patch" :value="String(state)" /> {{ count }}
                </span>
                <span v-if="!Object.keys(tool_patches.process_state_counts).length">none</span>
            </p>

            <h2 class="h-md">Patched loaded tools</h2>
            <GSelect
                v-model="stateFilter"
                class="w-auto mb-2"
                :options="stateOptions"
                aria-label="Patch state"
                data-filter="state" />
            <GTable
                id="tool-patches-tools"
                :fields="rowFields"
                :items="rows"
                :loading="loading"
                show-empty
                :empty-state="{ message: 'No loaded tool matched a tool patch file.' }"
                compact>
                <template v-slot:cell(state)="{ item }">
                    <ToolSecurityBadges type="patch" :value="item.state.state" />
                </template>
                <template v-slot:cell(tool)="{ item }">
                    <GLink :to="toolSecurityDetailRoute(item.tool.tool_id, item.tool.version)">
                        {{ item.tool.name || item.tool.tool_id }}
                    </GLink>
                    <div class="small text-muted">{{ item.tool.tool_id }} {{ item.tool.version }}</div>
                </template>
                <template v-slot:cell(kind)="{ item }">{{ item.state.kind }}</template>
                <template v-slot:cell(file)="{ item }">
                    <GButton
                        size="small"
                        color="blue"
                        outline
                        data-description="tool-patches-open-file"
                        @click="openFile(item.state.collection.name, item.state.path)">
                        {{ item.state.collection.name }}: {{ item.state.path }}
                    </GButton>
                </template>
                <template v-slot:cell(advisory)="{ item }">
                    <span v-if="item.state.advisory">
                        {{ item.state.advisory.code }}: {{ item.state.advisory.message || item.state.advisory.action }}
                    </span>
                </template>
                <template v-slot:cell(checks)="{ item }">
                    <div
                        v-for="(reason, index) in item.state.failed_checks ?? []"
                        :key="index"
                        class="small"
                        data-description="tool-patches-failed-check">
                        {{ reason }}
                    </div>
                    <span v-if="item.state.checks === 'passed'" data-description="tool-patches-checks-passed">
                        {{ item.state.state === "mismatch" ? "fixed some other way (checks pass)" : "passed" }}
                    </span>
                    <span
                        v-else-if="item.state.checks === 'unreadable'"
                        class="text-muted"
                        data-description="tool-patches-checks-unreadable">
                        checks unreadable
                    </span>
                    <div
                        v-for="(label, index) in item.state.unreadable_checks ?? []"
                        :key="`unreadable-${index}`"
                        class="small text-muted"
                        title="This Galaxy can't read this check, so it doesn't run"
                        data-description="tool-patches-unreadable-check">
                        not run: {{ label }}
                    </div>
                </template>
            </GTable>
        </div>

        <GAlert v-if="patchFileError" variant="danger" show>{{ patchFileError }}</GAlert>
        <div v-if="patchFile" class="border rounded p-2 mt-3" data-description="tool-patches-file">
            <h2 class="h-md">{{ patchFile.collection }}: {{ patchFile.path }}</h2>
            <GAlert v-if="patchFile.error" variant="warning" show>{{ patchFile.error }}</GAlert>
            <GAlert v-if="patchFile.ignored.length" variant="info" show data-description="tool-patches-ignored">
                This Galaxy ignores in this file: {{ patchFile.ignored.join(", ") }}.
            </GAlert>
            <p>
                Kind {{ patchFile.kind
                }}<span v-if="patchFile.reproducibility">, reproducibility {{ patchFile.reproducibility }}</span
                >. Matched by {{ patchFile.tools.join(", ") }}.
            </p>
            <p v-if="patchFile.reproducibility_doc">{{ patchFile.reproducibility_doc }}</p>
            <ul v-if="patchFile.upstream.length">
                <li v-for="upstream in patchFile.upstream" :key="upstream.merge_commit">
                    <a :href="`https://github.com/${upstream.repo}/pull/${upstream.pr}`" target="_blank" rel="noopener"
                        >{{ upstream.repo }}#{{ upstream.pr }}</a
                    >
                    ({{ upstream.merge_commit.slice(0, 12) }})
                </li>
            </ul>
            <p v-if="patchFile.advisory">
                Advisory {{ patchFile.advisory.code }}: {{ patchFile.advisory.reason }} ({{ advisoryFixedIn }},
                {{ patchFile.advisory.action }})
            </p>
            <div v-for="(op, index) in patchFile.ops" :key="index" class="mb-2" data-description="tool-patches-op">
                <strong>{{ op.op }}</strong> ({{ op.kind }}) at <code>{{ op.selector }}</code>
                <span v-if="op.position"> {{ op.position }}</span>
                <pre v-if="op.old" class="mb-1">- {{ op.old }}</pre>
                <pre v-if="op.new" class="mb-1">+ {{ op.new }}</pre>
            </div>
            <GButton size="small" outline data-description="tool-patches-raw-toggle" @click="showRaw = !showRaw">
                {{ showRaw ? "Hide" : "Show" }} the file
            </GButton>
            <pre v-if="showRaw" class="mt-2" data-description="tool-patches-raw">{{ patchFile.raw }}</pre>
        </div>
    </section>
</template>
