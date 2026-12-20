<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";

import {
    fetchToolAssessment,
    fetchToolSecurityOverview,
    type FindingModel,
    type ToolAssessment,
    type ToolSecurityOverview,
} from "@/api/toolSecurity";
import { errorMessageAsString } from "@/utils/simple-error";

import ToolSecurityBadges from "./ToolSecurityBadges.vue";
import GAlert from "@/components/BaseComponents/GAlert.vue";
import GButton from "@/components/BaseComponents/GButton.vue";
import GLink from "@/components/BaseComponents/GLink.vue";
import GTable from "@/components/Common/GTable.vue";

const props = defineProps<{
    toolId: string;
    toolVersion?: string | null;
}>();

const overview = ref<ToolSecurityOverview | null>(null);
const assessment = ref<ToolAssessment | null>(null);
const loading = ref(false);
const errorMessage = ref<string | null>(null);

const ruleDescriptions = computed(() =>
    Object.fromEntries((overview.value?.rules ?? []).map((rule) => [rule.rule, rule.description])),
);
const codeDescriptions = computed(() =>
    Object.fromEntries((overview.value?.codes ?? []).map((code) => [code.code, code.description])),
);
const severityRank = computed(() =>
    Object.fromEntries((overview.value?.severities ?? []).map((severity, index) => [severity, index])),
);

const findingFields = [
    { key: "severity", label: "Severity", sortable: true },
    { key: "rule", label: "Rule", sortable: true },
    { key: "kind", label: "Kind" },
    { key: "location", label: "Where" },
    { key: "message", label: "Finding" },
];

function sorted(findings: FindingModel[] | undefined) {
    return [...(findings ?? [])].sort(
        (a, b) => (severityRank.value[a.severity] ?? 99) - (severityRank.value[b.severity] ?? 99),
    );
}

const findings = computed(() => sorted(assessment.value?.review?.findings));
const uncheckedLocations = computed(() => Object.entries(assessment.value?.review?.uncheckable_locations ?? {}));

function patchFileRoute(collection: string, path: string) {
    return { path: "/admin/tool_patches", query: { collection, path } };
}

async function load() {
    loading.value = true;
    errorMessage.value = null;
    try {
        if (!overview.value) {
            overview.value = await fetchToolSecurityOverview(false);
        }
        assessment.value = await fetchToolAssessment(props.toolId, props.toolVersion);
    } catch (e) {
        errorMessage.value = errorMessageAsString(e);
    } finally {
        loading.value = false;
    }
}

watch(() => [props.toolId, props.toolVersion], load);
onMounted(load);
</script>

<template>
    <section aria-labelledby="tool-security-detail-heading">
        <h1 id="tool-security-detail-heading" class="h-lg">
            Tool Security Review: {{ assessment?.name || props.toolId }}
        </h1>
        <p><GLink to="/admin/tool_security">All tools</GLink></p>
        <GAlert v-if="errorMessage" variant="danger" show>{{ errorMessage }}</GAlert>
        <div v-if="assessment" data-description="tool-security-detail">
            <dl class="row">
                <dt class="col-sm-2">Id</dt>
                <dd class="col-sm-10">{{ assessment.tool_id }}</dd>
                <dt class="col-sm-2">Version</dt>
                <dd class="col-sm-10">{{ assessment.version }}</dd>
                <dt v-if="assessment.tool_shed_repository" class="col-sm-2">Repository</dt>
                <dd v-if="assessment.tool_shed_repository" class="col-sm-10">
                    {{ assessment.tool_shed_repository.tool_shed }}: {{ assessment.tool_shed_repository.owner }}/{{
                        assessment.tool_shed_repository.name
                    }}
                    ({{ assessment.tool_shed_repository.changeset_revision }})
                </dd>
                <dt class="col-sm-2">File</dt>
                <dd class="col-sm-10">{{ assessment.config_file }}</dd>
                <dt class="col-sm-2">Status</dt>
                <dd class="col-sm-10" data-description="tool-security-status">
                    <ToolSecurityBadges type="status" :value="assessment.status" />
                    <span v-if="assessment.exclusion"> Not refused: {{ assessment.exclusion }}.</span>
                    <span v-if="assessment.error"> The review raised {{ assessment.error }}.</span>
                </dd>
            </dl>
            <GAlert v-for="(note, index) in assessment.notes" :key="index" variant="warning" show>{{ note }}</GAlert>
            <GButton class="mb-3" :disabled="loading" data-description="tool-security-rerun" @click="load">
                Re-run review
            </GButton>

            <h2 class="h-md">Outstanding rules</h2>
            <p v-if="!Object.keys(assessment.dispositions ?? {}).length">None.</p>
            <ul v-else data-description="tool-security-dispositions">
                <li v-for="(disposition, rule) in assessment.dispositions" :key="rule">
                    {{ rule }}
                    <ToolSecurityBadges type="severity" :value="assessment.severities?.[rule] ?? ''" />
                    <ToolSecurityBadges type="disposition" :value="disposition" />
                </li>
            </ul>

            <h2 class="h-md">Tool patches</h2>
            <p v-if="!(assessment.patches ?? []).length">No tool patch file matched this tool.</p>
            <div
                v-for="(state, index) in assessment.patches"
                :key="index"
                class="border rounded p-2 mb-2"
                data-description="tool-security-patch-state">
                <ToolSecurityBadges type="patch" :value="state.state" />
                {{ state.kind }} patch from {{ state.collection.name }} {{ state.collection.version }}:
                <GLink :to="patchFileRoute(state.collection.name, state.path)">{{ state.path }}</GLink>
                <div v-for="upstream in state.upstream" :key="upstream.merge_commit" class="small">
                    Upstream:
                    <a :href="`https://github.com/${upstream.repo}/pull/${upstream.pr}`" target="_blank" rel="noopener"
                        >{{ upstream.repo }}#{{ upstream.pr }}</a
                    >
                </div>
                <div v-if="state.reproducibility" class="small">
                    Reproducibility: {{ state.reproducibility }}. {{ state.reproducibility_doc }}
                </div>
                <div v-if="state.advisory" class="small" data-description="tool-security-patch-advisory">
                    Advisory {{ state.advisory.code
                    }}<span v-if="state.advisory.vulnerable"> (vulnerable: {{ state.advisory.vulnerable }})</span
                    ><span v-if="state.state === 'applied'">, still open after the patch</span>:
                    {{ state.advisory.message || state.advisory.action }}
                </div>
                <div v-if="state.checks === 'failed'" class="small" data-description="tool-security-patch-checks">
                    Its checks find in this tool: {{ (state.failed_checks ?? []).join(" ") }}
                </div>
                <div v-else-if="state.checks === 'passed'" class="small" data-description="tool-security-patch-checks">
                    <span v-if="state.state === 'mismatch'">Its checks pass on this tool: fixed some other way.</span>
                    <span v-else>Its checks pass on this tool.</span>
                </div>
                <div
                    v-else-if="state.checks === 'unreadable'"
                    class="small"
                    data-description="tool-security-patch-checks">
                    None of its checks this Galaxy reads fails on this tool.
                </div>
                <div
                    v-if="state.unreadable_checks?.length"
                    class="small text-muted"
                    data-description="tool-security-patch-unreadable-checks">
                    Checks this Galaxy can't read, so doesn't run (a later Galaxy runs them):
                    {{ state.unreadable_checks.map((label) => `"${label}"`).join(", ") }}
                </div>
                <div v-if="state.detail" class="small text-muted">{{ state.detail }}</div>
            </div>

            <h2 class="h-md">Findings</h2>
            <p class="text-muted">The review of the source this tool runs, after its tool patches.</p>
            <GTable
                id="tool-security-findings"
                :fields="findingFields"
                :items="findings"
                show-empty
                :empty-state="{ message: 'The review reports no finding.' }"
                compact>
                <template v-slot:cell(severity)="{ item }">
                    <ToolSecurityBadges type="severity" :value="item.severity" />
                </template>
                <template v-slot:cell(rule)="{ item }">
                    <span :title="ruleDescriptions[item.rule]" data-description="tool-security-finding-rule">{{
                        item.rule
                    }}</span>
                </template>
                <template v-slot:cell(location)="{ item }">
                    {{ item.location }}<span v-if="item.line">, line {{ item.line }}</span>
                    <div v-if="item.params.length" class="small text-muted">{{ item.params.join(", ") }}</div>
                </template>
                <template v-slot:cell(message)="{ item }">
                    {{ item.message }}
                    <div class="small text-muted">{{ ruleDescriptions[item.rule] }}</div>
                </template>
            </GTable>

            <h2 class="h-md">Unsure</h2>
            <p class="text-muted">What the review cannot decide. These refuse nothing.</p>
            <p v-if="!(assessment.review?.codes ?? []).length && !uncheckedLocations.length">Nothing.</p>
            <ul data-description="tool-security-codes">
                <li v-for="code in assessment.review?.codes ?? []" :key="code.code">
                    <strong>{{ code.code }}</strong
                    >: {{ code.reason }}
                    <div class="small text-muted">{{ codeDescriptions[code.code] }}</div>
                </li>
                <li v-for="[location, reason] in uncheckedLocations" :key="location">
                    unchecked {{ location }}: {{ reason }}
                </li>
            </ul>

            <div v-if="assessment.patch_review" data-description="tool-security-patch-review">
                <h2 class="h-md">Before patching</h2>
                <ul>
                    <li v-for="(finding, index) in sorted(assessment.patch_review.before.findings)" :key="index">
                        <ToolSecurityBadges type="severity" :value="finding.severity" /> {{ finding.rule }} at
                        {{ finding.location }}
                    </li>
                </ul>
                <h3 class="h-sm">Cleared by the patches</h3>
                <p v-if="!assessment.patch_review.cleared?.length">None.</p>
                <ul data-description="tool-security-cleared">
                    <li v-for="(finding, index) in assessment.patch_review.cleared" :key="index">
                        <ToolSecurityBadges type="severity" :value="finding.severity" /> {{ finding.rule }} at
                        {{ finding.location }}
                    </li>
                </ul>
                <h3 class="h-sm">Introduced by the patches</h3>
                <p v-if="!assessment.patch_review.introduced?.length">None.</p>
                <ul data-description="tool-security-introduced">
                    <li v-for="(finding, index) in assessment.patch_review.introduced" :key="index">
                        <ToolSecurityBadges type="severity" :value="finding.severity" /> {{ finding.rule }} at
                        {{ finding.location }}
                    </li>
                </ul>
                <h3 class="h-sm">Notes added by the patches</h3>
                <p v-if="!assessment.patch_review.notes_added?.length">None.</p>
                <ul>
                    <li v-for="(note, index) in assessment.patch_review.notes_added" :key="index">{{ note }}</li>
                </ul>
            </div>
        </div>
    </section>
</template>
