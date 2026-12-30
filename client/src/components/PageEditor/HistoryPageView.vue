<script setup lang="ts">
import { faPlus, faSpinner } from "@fortawesome/free-solid-svg-icons";
import { FontAwesomeIcon } from "@fortawesome/vue-fontawesome";
import { BAlert } from "bootstrap-vue";
import { computed, onMounted, onUnmounted, watch } from "vue";
import { useRouter } from "vue-router/composables";

import { PAGE_LABELS } from "@/components/Page/constants";
import { useConfirmDialog } from "@/composables/confirmDialog.js";
import { useToast } from "@/composables/toast";
import { pushUnlessMovedOn, trackLocation, useWindowAwareNavigation } from "@/composables/windowAwareNavigation";
import { usePageEditorStore } from "@/stores/pageEditorStore";
import { errorMessageAsString } from "@/utils/simple-error.js";

import { pageEditUrl } from "./pageUrls";

import HistoryPageList from "./HistoryPageList.vue";
import PageEditorView from "./PageEditorView.vue";

const props = defineProps<{
    historyId: string;
    invocationId?: string;
    pageId?: string;
    displayOnly?: boolean;
}>();

const Toast = useToast();

const { confirm } = useConfirmDialog();
const router = useRouter();
const { pushToFrameOrPage } = useWindowAwareNavigation();
const store = usePageEditorStore();
const labels = computed(() => (props.invocationId ? PAGE_LABELS.invocation : PAGE_LABELS.history));
const context = computed(() => ({ historyId: props.historyId, invocationId: props.invocationId }));

onMounted(loadList);

onUnmounted(() => {
    store.$reset();
});

watch(() => [props.historyId, props.invocationId, props.pageId], loadList);

/** PageEditorView loads single pages itself and doesn't show the list. */
async function loadList() {
    if (props.historyId && !props.pageId) {
        await store.loadPages(props.historyId, props.invocationId);
    }
}

function handleView(viewingPageId: string) {
    const page = store.pages.find((n) => n.id === viewingPageId);
    const pageTitle = page?.title || labels.value.entityName;
    const inlineUrl = props.invocationId
        ? `/workflows/invocations/${props.invocationId}/reports?id=${viewingPageId}`
        : `/histories/${props.historyId}/pages/${viewingPageId}?displayOnly=true`;

    pushToFrameOrPage({
        framedUrl: `/pages/editor?id=${viewingPageId}&displayOnly=true&hideHeader=true`,
        inlineUrl,
        title: `${labels.value.entityName}: ${pageTitle}`,
    });
}

async function handleCreate() {
    const { entityName, entityNamePlural } = labels.value;
    const confirmed = await confirm(
        `A new ${entityName} will be created and will be added to the list of ${entityNamePlural} for this ${props.invocationId ? "invocation" : "history"}. Do you want to proceed?`,
        {
            title: `Create new ${entityName}?`,
            okText: `Create ${entityName}`,
            okIcon: faPlus,
        },
    );
    if (!confirmed) {
        return;
    }

    const stillHere = trackLocation(router);
    try {
        const createdPage = await store.createPage(context.value);
        pushUnlessMovedOn(router, pageEditUrl(context.value, createdPage.id), stillHere, `Your new ${entityName}`);
    } catch (error) {
        Toast.error(errorMessageAsString(error), `Failed to create ${entityName.toLowerCase()}`);
    }
}

function handleEdit(editingPageId: string) {
    router.push(pageEditUrl(context.value, editingPageId));
}
</script>

<template>
    <div class="history-page-view d-flex flex-column h-100" data-description="history page view">
        <PageEditorView
            v-if="pageId"
            :page-id="pageId"
            :history-id="historyId"
            :invocation-id="invocationId"
            :display-only="displayOnly" />

        <template v-else>
            <BAlert v-if="store.error" variant="danger" show dismissible @dismissed="store.error = null">
                {{ store.error }}
            </BAlert>

            <BAlert v-if="store.isLoadingList" variant="info" show>
                <FontAwesomeIcon :icon="faSpinner" spin />
                Loading {{ labels.entityNamePlural.toLowerCase() }}...
            </BAlert>

            <HistoryPageList
                v-else
                :history-id="props.historyId"
                :invocation-id="props.invocationId"
                :pages="store.pages"
                @view-runtime-report="router.push(`/workflows/invocations/${props.invocationId}/report`)"
                @edit="handleEdit"
                @view="handleView"
                @create="handleCreate" />
        </template>
    </div>
</template>

<style scoped>
.history-page-view {
    background: var(--body-bg);
}
</style>
