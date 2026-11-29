<script setup lang="ts">
import { BFormInput } from "bootstrap-vue";
import { computed, onMounted, reactive, ref, watch } from "vue";

import {
    fetchToolAssessments,
    fetchToolSecurityOverview,
    type ToolAssessment,
    toolSecurityDetailRoute,
    type ToolSecurityListQuery,
    type ToolSecurityOverview,
} from "@/api/toolSecurity";
import { errorMessageAsString } from "@/utils/simple-error";

import ToolSecurityBadges from "./ToolSecurityBadges.vue";
import GAlert from "@/components/BaseComponents/GAlert.vue";
import GCheckbox from "@/components/BaseComponents/GCheckbox.vue";
import GLink from "@/components/BaseComponents/GLink.vue";
import GPagination from "@/components/BaseComponents/GPagination.vue";
import GSelect from "@/components/BaseComponents/GSelect.vue";
import GTable from "@/components/Common/GTable.vue";

const overview = ref<ToolSecurityOverview | null>(null);
const tools = ref<ToolAssessment[]>([]);
const loading = ref(true);
const currentPage = ref(1);
const PER_PAGE = 50;
const errorMessage = ref<string | null>(null);

const filters = reactive({
    status: null as string | null,
    disposition: null as string | null,
    kind: null as string | null,
    min_severity: null as string | null,
    patched: null as string | null,
    has_codes: false,
    advisories: false,
    q: "",
});

function options(values: string[], any: string) {
    return [{ value: null, text: any }, ...values.map((value) => ({ value, text: value.replace(/_/g, " ") }))];
}

const statusOptions = options(["reviewed", "not_reviewed", "review_failed", "excluded"], "Any status");
const dispositionOptions = options(["refused", "would_refuse", "below_threshold"], "Any disposition");
const kindOptions = options(["vulnerability", "capability"], "Any kind");
const patchedOptions = options(["any", "applied", "mismatch", "none"], "Patched or not");
const severityOptions = computed(() => options(overview.value?.severities ?? [], "Any severity"));

const fields = [
    { key: "tool", label: "Tool" },
    { key: "version", label: "Version" },
    { key: "repository", label: "Repository" },
    { key: "status", label: "Status" },
    { key: "max_severity", label: "Worst" },
    { key: "rules", label: "Rules" },
    { key: "codes", label: "Codes" },
    { key: "patches", label: "Patch states" },
    { key: "advisories", label: "Advisories" },
];

const mode = computed(() => overview.value?.mode);
const summary = computed(() => overview.value?.summary);
const counts = computed(() => {
    const s = summary.value;
    if (!s) {
        return [];
    }
    return [
        { id: "tools", label: "Tools", value: s.tools },
        { id: "reviewed", label: "Reviewed", value: s.by_status.reviewed ?? 0 },
        { id: "not-reviewed", label: "Not reviewed", value: s.by_status.not_reviewed ?? 0 },
        { id: "excluded", label: "Left out", value: s.by_status.excluded ?? 0 },
        { id: "review-failed", label: "Review failed", value: s.by_status.review_failed ?? 0 },
        {
            id: "refusing",
            label: mode.value === "refusing" ? "Refused" : "Would refuse",
            value: s.by_disposition[mode.value === "refusing" ? "refused" : "would_refuse"] ?? 0,
        },
        { id: "codes", label: "With uncheckable codes", value: s.with_codes },
        { id: "advisories", label: "With outstanding advisories", value: s.with_outstanding_advisories },
    ];
});

function query(): ToolSecurityListQuery {
    const q: ToolSecurityListQuery = {};
    for (const key of ["status", "disposition", "kind", "min_severity", "patched"] as const) {
        if (filters[key]) {
            (q as Record<string, unknown>)[key] = filters[key];
        }
    }
    if (filters.has_codes) {
        q.has_codes = true;
    }
    if (filters.advisories) {
        q.advisories = true;
    }
    if (filters.q) {
        q.q = filters.q;
    }
    return q;
}

// Only the newest request's answer is shown: filters can change while an older one is on its way.
let latestRequest = 0;

async function loadTools() {
    const request = ++latestRequest;
    try {
        const loaded = await fetchToolAssessments(query());
        if (request === latestRequest) {
            tools.value = loaded;
            currentPage.value = 1;
            errorMessage.value = null;
        }
    } catch (e) {
        if (request === latestRequest) {
            errorMessage.value = errorMessageAsString(e);
        }
    }
}

function repository(tool: ToolAssessment) {
    const repo = tool.tool_shed_repository;
    return repo ? `${repo.owner}/${repo.name} (${repo.changeset_revision})` : "";
}

function patchStates(tool: ToolAssessment) {
    return [...new Set((tool.patches ?? []).map((state) => state.state))];
}

watch(filters, loadTools);

onMounted(async () => {
    try {
        const [loaded] = await Promise.all([fetchToolSecurityOverview(), loadTools()]);
        overview.value = loaded;
    } catch (e) {
        errorMessage.value = errorMessageAsString(e);
    } finally {
        loading.value = false;
    }
});
</script>

<template>
    <section aria-labelledby="tool-security-heading">
        <h1 id="tool-security-heading" class="h-lg">Tool Security Review</h1>
        <GAlert v-if="errorMessage" variant="danger" show>{{ errorMessage }}</GAlert>
        <div v-if="overview">
            <GAlert variant="info" show data-description="tool-security-mode">
                <span v-if="mode === 'refusing'">
                    Tools are reviewed when they load, after their tool patches. Jobs of tools with a finding at or
                    above <strong>{{ overview.severity }}</strong> are refused.
                </span>
                <span v-else-if="mode === 'reporting'">
                    Tools are reviewed when they load, after their tool patches (report mode). Findings at or above
                    <strong>{{ overview.severity }}</strong> would refuse a tool's jobs if refusal were on; nothing is
                    refused.
                </span>
                <span v-else>
                    Reviews are not computed at load: enable <code>tool_security_review_static_findings</code> to list
                    every tool's findings here. Each tool can still be reviewed from its page below, and
                    <code>galaxy-tool-security-report -c galaxy.yml</code> writes the findings of every configured tool,
                    as JSON, from the command line.
                </span>
            </GAlert>
            <p class="text-muted" data-description="tool-security-review-version">
                Reviews are of the analyser of Galaxy {{ overview.review_version }}; a review kept by another version is
                redone when its tool next loads.
            </p>
            <p class="text-muted">
                Outstanding findings are those left after every tool patch, on tools the reviews do not leave out. This
                page is for administrators only: it shows which tools of this server are open.
            </p>
            <div class="d-flex flex-wrap mb-3" data-description="tool-security-counts">
                <div
                    v-for="count in counts"
                    :key="count.id"
                    class="border rounded p-2 mr-2 mb-2 text-center"
                    :data-count="count.id">
                    <div class="h-md">{{ count.value }}</div>
                    <div class="small">{{ count.label }}</div>
                </div>
            </div>
            <div class="d-flex flex-wrap align-items-center mb-2" data-description="tool-security-filters">
                <BFormInput
                    v-model="filters.q"
                    class="w-auto mr-2 mb-1"
                    placeholder="Tool id or name"
                    debounce="300"
                    aria-label="Tool id or name"
                    data-filter="q" />
                <GSelect
                    v-model="filters.status"
                    class="w-auto mr-2 mb-1"
                    :options="statusOptions"
                    aria-label="Review status"
                    data-filter="status" />
                <GSelect
                    v-model="filters.disposition"
                    class="w-auto mr-2 mb-1"
                    :options="dispositionOptions"
                    aria-label="Disposition"
                    data-filter="disposition" />
                <GSelect
                    v-model="filters.kind"
                    class="w-auto mr-2 mb-1"
                    :options="kindOptions"
                    aria-label="Finding kind"
                    data-filter="kind" />
                <GSelect
                    v-model="filters.min_severity"
                    class="w-auto mr-2 mb-1"
                    :options="severityOptions"
                    aria-label="Lowest severity"
                    data-filter="min_severity" />
                <GSelect
                    v-model="filters.patched"
                    class="w-auto mr-2 mb-1"
                    :options="patchedOptions"
                    aria-label="Patch state"
                    data-filter="patched" />
                <GCheckbox v-model="filters.has_codes" class="mr-2" data-filter="has_codes">
                    Uncheckable codes
                </GCheckbox>
                <GCheckbox v-model="filters.advisories" data-filter="advisories">Outstanding advisories</GCheckbox>
            </div>
            <GTable
                id="tool-security-table"
                :fields="fields"
                :items="tools"
                :loading="loading"
                show-empty
                :empty-state="{ message: 'No loaded tool matches these filters.' }"
                :per-page="PER_PAGE"
                :current-page="currentPage"
                compact>
                <template v-slot:cell(tool)="{ item }">
                    <GLink
                        :to="toolSecurityDetailRoute(item.tool_id, item.version)"
                        data-description="tool-security-tool">
                        {{ item.name || item.tool_id }}
                    </GLink>
                    <div class="small text-muted">{{ item.tool_id }}</div>
                </template>
                <template v-slot:cell(repository)="{ item }">{{ repository(item) }}</template>
                <template v-slot:cell(status)="{ item }">
                    <ToolSecurityBadges type="status" :value="item.status" />
                    <div v-if="item.exclusion" class="small text-muted">not refused: {{ item.exclusion }}</div>
                </template>
                <template v-slot:cell(max_severity)="{ item }">
                    <ToolSecurityBadges v-if="item.max_severity" type="severity" :value="item.max_severity" />
                </template>
                <template v-slot:cell(rules)="{ item }">
                    <div v-for="(disposition, rule) in item.dispositions" :key="rule" class="text-nowrap">
                        {{ rule }}
                        <ToolSecurityBadges type="severity" :value="item.severities[rule] ?? ''" />
                        <ToolSecurityBadges type="disposition" :value="disposition" />
                    </div>
                </template>
                <template v-slot:cell(codes)="{ item }">
                    <div v-for="code in item.codes" :key="code" class="small">{{ code }}</div>
                </template>
                <template v-slot:cell(patches)="{ item }">
                    <ToolSecurityBadges v-for="state in patchStates(item)" :key="state" type="patch" :value="state" />
                </template>
                <template v-slot:cell(advisories)="{ item }">
                    <div
                        v-for="(state, index) in item.advisories_outstanding"
                        :key="index"
                        class="small"
                        data-description="tool-security-advisory">
                        <ToolSecurityBadges type="patch" :value="state.state" />
                        <span v-if="state.advisory">{{ state.advisory.code }}</span>
                    </div>
                </template>
            </GTable>
            <GPagination
                v-if="tools.length > PER_PAGE"
                v-model="currentPage"
                class="mt-2"
                :total-rows="tools.length"
                :per-page="PER_PAGE"
                aria-label="Tool pages" />
        </div>
    </section>
</template>
