import { defineStore } from "pinia";
import { computed, ref } from "vue";

import { fetchInvocationReport } from "@/api/invocations";
import {
    createHistoryPage,
    type CreateHistoryPagePayload,
    deleteHistoryPage,
    fetchHistoryPage,
    fetchHistoryPages,
    fetchPageRevision,
    fetchPageRevisions,
    type HistoryPageDetails,
    type HistoryPageSummary,
    type PageRevisionDetails,
    type PageRevisionSummary,
    revertPageRevision,
    updateHistoryPage,
    type UpdateHistoryPagePayload,
} from "@/api/pages";
import { ERROR_MESSAGES, PAGE_LABELS } from "@/components/Page/constants";
import { useUserLocalStorage } from "@/composables/userLocalStorage";
import { errorMessageAsString } from "@/utils/simple-error";

export type PageEditorMode = "history" | "standalone" | "invocation";

/** What a page is attached to. */
export interface PageContext {
    historyId: string;
    invocationId?: string;
}

export const usePageEditorStore = defineStore("pageEditor", () => {
    const mode = ref<PageEditorMode>("history");
    const pages = ref<HistoryPageSummary[]>([]);
    const currentPage = ref<HistoryPageDetails | null>(null);
    const originalContent = ref("");
    const currentContent = ref("");
    const originalTitle = ref("");
    const currentTitle = ref("");
    const isLoadingList = ref(false);
    const isLoadingPage = ref(false);
    const isSaving = ref(false);
    const error = ref<string | null>(null);
    const chatError = ref<string | null>(null);
    const currentContext = ref<{ historyId: string | null; invocationId?: string }>({ historyId: null });

    // Per-history "current page" ID persisted across sessions
    const currentPageIds = useUserLocalStorage<Record<string, string>>("history-page-current", {});

    // Per-page chat exchange ID persisted across panel close/reopen
    const currentChatExchangeIds = useUserLocalStorage<Record<string, string | null>>("history-page-chat-exchange", {});

    // Revision state
    const revisions = ref<PageRevisionSummary[]>([]);
    const selectedRevision = ref<PageRevisionDetails | null>(null);
    const isLoadingRevisions = ref(false);
    const isLoadingRevision = ref(false);
    const isReverting = ref(false);
    const previousRevisionContent = ref<string | null>(null);
    const revisionViewMode = ref<"preview" | "changes_current" | "changes_previous">("preview");
    const showRevisions = ref(false);

    const hasPages = computed(() => pages.value.length > 0);
    const hasCurrentPage = computed(() => currentPage.value !== null);
    const historyId = computed(() => currentContext.value.historyId);
    const isDirty = computed(
        () => currentContent.value !== originalContent.value || currentTitle.value !== originalTitle.value,
    );
    const canSave = computed(() => isDirty.value && !isSaving.value);
    const revisionCount = computed(() => revisions.value.length);
    const hasRevisions = computed(() => revisions.value.length > 1);
    const isNewestRevision = computed(
        () => selectedRevision.value !== null && selectedRevision.value.id === revisions.value[0]?.id,
    );
    const isOldestRevision = computed(
        () =>
            selectedRevision.value !== null &&
            selectedRevision.value.id === revisions.value[revisions.value.length - 1]?.id,
    );

    function setCurrentContext(historyId: string | null, invocationId?: string) {
        currentContext.value = { historyId, invocationId };
    }

    async function loadPages(newHistoryId: string, invocationId?: string) {
        setCurrentContext(newHistoryId, invocationId);
        const context = currentContext.value;
        // Every load and view sets a new context, so an answer for an earlier one is ignored
        const stillCurrent = () => context === currentContext.value;
        isLoadingList.value = true;
        error.value = null;
        try {
            const data = await fetchHistoryPages(newHistoryId, invocationId);
            if (stillCurrent()) {
                pages.value = data;
            }
        } catch (e: unknown) {
            if (stillCurrent()) {
                error.value = errorMessageAsString(e) || ERROR_MESSAGES.loadList;
            }
        } finally {
            if (stillCurrent()) {
                isLoadingList.value = false;
            }
        }
    }

    // Bumped whenever the open page is loaded or cleared
    let pageLoadGeneration = 0;

    /** Tells whether the page open now is still the one, so that late answers for another can be ignored. */
    function trackOpenPage() {
        const generation = pageLoadGeneration;
        return () => generation === pageLoadGeneration;
    }

    async function loadPageById(pageId: string) {
        const forHistoryId = historyId.value;
        if (["history", "invocation"].includes(mode.value) && !forHistoryId) {
            return;
        }
        pageLoadGeneration++;
        const stillOpen = trackOpenPage();
        isLoadingPage.value = true;
        error.value = null;
        try {
            const data = await fetchHistoryPage(pageId);
            if (stillOpen()) {
                setPage(data);
                if (forHistoryId) {
                    setCurrentPageId(forHistoryId, pageId);
                }
            }
        } catch (e: unknown) {
            if (stillOpen()) {
                error.value = errorMessageAsString(e) || ERROR_MESSAGES.loadPage;
            }
        } finally {
            if (stillOpen()) {
                isLoadingPage.value = false;
            }
        }
    }

    function setPage(page: HistoryPageDetails | null) {
        currentPage.value = page;
        // Use content_editor (raw) for the editor, not content (expanded for rendering)
        const editorContent = page?.content_editor ?? page?.content ?? "";
        originalContent.value = editorContent;
        currentContent.value = editorContent;
        originalTitle.value = page?.title || "";
        currentTitle.value = page?.title || "";
    }

    /** Load any page by ID — works in both history and standalone modes. */
    async function loadPage(pageId: string) {
        return loadPageById(pageId);
    }

    /**
     * Create a page without opening it; the editor loads it from its own URL.
     * Without `content`, a page for an invocation starts from that invocation's report.
     */
    async function createPage(
        { historyId, invocationId }: PageContext,
        { title, content }: { title?: string; content?: string } = {},
    ): Promise<HistoryPageDetails> {
        error.value = null;
        try {
            const labels = invocationId ? PAGE_LABELS.invocation : PAGE_LABELS.standalone;
            const payload: CreateHistoryPagePayload = {
                title: title || labels.defaultTitle,
                history_id: historyId,
                content_format: "markdown",
            };
            if (invocationId) {
                payload.invocation_id = invocationId;
            }
            if (content !== undefined) {
                payload.content = content;
            } else if (invocationId) {
                // The server fills in the report's text, but doesn't title the page after it
                const report = await fetchInvocationReport(invocationId);
                if (report.title) {
                    payload.title = `${report.title} ${labels.entityName}`;
                }
            }
            return await createHistoryPage(payload);
        } catch (e: unknown) {
            error.value = errorMessageAsString(e) || ERROR_MESSAGES.createPage;
            throw e;
        }
    }

    async function savePage(editSource?: string) {
        if (!currentPage.value || !isDirty.value) {
            return;
        }
        // In standalone mode, default edit_source to "user"
        if (mode.value === "standalone" && editSource === undefined) {
            editSource = "user";
        }
        isSaving.value = true;
        error.value = null;
        try {
            const { id } = currentPage.value;
            const stillOpen = trackOpenPage();
            const content = currentContent.value;
            const title = currentTitle.value;
            const payload: UpdateHistoryPagePayload = {
                content,
                content_format: "markdown",
                title: title || undefined,
                edit_source: editSource,
            };
            const data = await updateHistoryPage(id, payload);
            if (stillOpen()) {
                currentPage.value = data;
                // The baseline is what was sent: the answer may be transformed for rendering by
                // rewrite_content_for_export, and the user may have typed more in the meantime.
                originalContent.value = content;
                originalTitle.value = title;
            }
            // Sync the pages list so handleSelect reads the updated title
            const idx = pages.value.findIndex((n) => n.id === data.id);
            if (idx !== -1) {
                pages.value[idx] = {
                    ...pages.value[idx]!,
                    title,
                    update_time: data.update_time,
                };
            }
        } catch (e: unknown) {
            error.value = errorMessageAsString(e) || ERROR_MESSAGES.savePage;
            throw e;
        } finally {
            isSaving.value = false;
        }
    }

    async function deleteCurrentPage() {
        if (!historyId.value || !currentPage.value) {
            return;
        }
        try {
            const deletedId = currentPage.value.id;
            await deleteHistoryPage(deletedId);
            clearCurrentPageId(historyId.value);
            clearCurrentChatExchangeId(deletedId);
            clearCurrentPage();
            await loadPages(historyId.value);
        } catch (e: unknown) {
            error.value = errorMessageAsString(e) || ERROR_MESSAGES.deletePage;
            throw e;
        }
    }

    function updateContent(content: string) {
        currentContent.value = content;
    }

    function updateTitle(title: string) {
        currentTitle.value = title;
    }

    function discardChanges() {
        currentContent.value = originalContent.value;
        currentTitle.value = originalTitle.value;
    }

    function clearCurrentPage() {
        pageLoadGeneration++;
        isLoadingPage.value = false;
        setPage(null);
        chatError.value = null;
        clearRevisionState();
    }

    // --- Current page resolution ---

    function getCurrentPageId(forHistoryId: string): string | null {
        return currentPageIds.value[forHistoryId] || null;
    }

    function setCurrentPageId(forHistoryId: string, pageId: string) {
        currentPageIds.value = { ...currentPageIds.value, [forHistoryId]: pageId };
    }

    function clearCurrentPageId(forHistoryId: string) {
        const { [forHistoryId]: _removed, ...rest } = currentPageIds.value;
        currentPageIds.value = rest;
    }

    // --- Chat exchange persistence ---

    function getCurrentChatExchangeId(pageId: string): string | null {
        return currentChatExchangeIds.value[pageId] ?? null;
    }

    function setCurrentChatExchangeId(pageId: string, exchangeId: string | null) {
        currentChatExchangeIds.value = { ...currentChatExchangeIds.value, [pageId]: exchangeId };
    }

    function clearCurrentChatExchangeId(pageId: string) {
        const { [pageId]: _removed, ...rest } = currentChatExchangeIds.value;
        currentChatExchangeIds.value = rest;
    }

    /**
     * The page last opened for a history, else its newest, else a new one. Leaves the open page
     * and list alone: they may belong to another history.
     */
    async function resolveCurrentPage(forHistoryId: string): Promise<HistoryPageSummary> {
        const historyPages = await fetchHistoryPages(forHistoryId);
        const storedId = getCurrentPageId(forHistoryId);
        const [newest] = [...historyPages].sort(
            (a, b) => new Date(b.update_time).getTime() - new Date(a.update_time).getTime(),
        );
        const page =
            historyPages.find((n) => n.id === storedId) ??
            newest ??
            (await createHistoryPage({
                title: "",
                history_id: forHistoryId,
                content: null,
                content_format: "markdown",
            }));
        setCurrentPageId(forHistoryId, page.id);
        return page;
    }

    // --- Revision actions ---

    async function loadRevisions() {
        if (!currentPage.value) {
            return;
        }
        const stillOpen = trackOpenPage();
        isLoadingRevisions.value = true;
        try {
            const data = await fetchPageRevisions(currentPage.value.id, { sortDesc: true });
            if (stillOpen()) {
                revisions.value = data;
            }
        } catch (e: unknown) {
            if (stillOpen()) {
                error.value = errorMessageAsString(e) || ERROR_MESSAGES.loadRevisions;
            }
        } finally {
            isLoadingRevisions.value = false;
        }
    }

    async function loadRevision(revisionId: string) {
        if (!currentPage.value) {
            return;
        }
        const { id } = currentPage.value;
        const stillOpen = trackOpenPage();
        isLoadingRevision.value = true;
        try {
            const revision = await fetchPageRevision(id, revisionId);
            if (!stillOpen()) {
                return;
            }
            selectedRevision.value = revision;
            // Fetch predecessor revision content
            const idx = revisions.value.findIndex((r) => r.id === revisionId);
            if (idx >= 0 && idx + 1 < revisions.value.length) {
                const predecessorId = revisions.value[idx + 1]!.id;
                const predecessor = await fetchPageRevision(id, predecessorId);
                if (stillOpen()) {
                    previousRevisionContent.value = predecessor.content || "";
                }
            } else {
                previousRevisionContent.value = null;
            }
        } catch (e: unknown) {
            if (stillOpen()) {
                error.value = errorMessageAsString(e) || ERROR_MESSAGES.loadRevision;
            }
        } finally {
            isLoadingRevision.value = false;
        }
    }

    async function restoreRevision(revisionId: string) {
        if (!currentPage.value) {
            return;
        }
        const { id } = currentPage.value;
        const stillOpen = trackOpenPage();
        isReverting.value = true;
        try {
            await revertPageRevision(id, revisionId);
            if (!stillOpen()) {
                return;
            }
            // Revert returns the new revision; reload the full page to get updated details
            await loadPageById(id);
            if (currentPage.value?.id !== id) {
                return;
            }
            selectedRevision.value = null;
            showRevisions.value = false;
            await loadRevisions();
        } catch (e: unknown) {
            if (stillOpen()) {
                error.value = errorMessageAsString(e) || ERROR_MESSAGES.restoreRevision;
            }
        } finally {
            isReverting.value = false;
        }
    }

    function toggleRevisions() {
        showRevisions.value = !showRevisions.value;
        if (showRevisions.value) {
            loadRevisions();
        } else {
            selectedRevision.value = null;
        }
    }

    function clearSelectedRevision() {
        selectedRevision.value = null;
        previousRevisionContent.value = null;
        revisionViewMode.value = "preview";
    }

    function clearRevisionState() {
        revisions.value = [];
        selectedRevision.value = null;
        previousRevisionContent.value = null;
        isLoadingRevisions.value = false;
        isLoadingRevision.value = false;
        isReverting.value = false;
        showRevisions.value = false;
        revisionViewMode.value = "preview";
    }

    /** Reset ephemeral state. Does NOT clear currentPageIds (persisted cross-session). */
    function $reset() {
        mode.value = "history";
        pages.value = [];
        clearCurrentPage();
        isLoadingList.value = false;
        isSaving.value = false;
        error.value = null;
        currentContext.value = { historyId: null };
    }

    return {
        mode,
        pages,
        currentPage,
        currentContent,
        currentTitle,
        isLoadingList,
        isLoadingPage,
        isSaving,
        error,
        chatError,
        setCurrentContext,
        historyId,
        hasPages,
        hasCurrentPage,
        isDirty,
        canSave,
        loadPages,
        loadPageById,
        loadPage,
        createPage,
        savePage,
        deleteCurrentPage,
        updateContent,
        updateTitle,
        discardChanges,
        clearCurrentPage,
        // Current page resolution
        currentPageIds,
        getCurrentPageId,
        setCurrentPageId,
        clearCurrentPageId,
        resolveCurrentPage,
        // Chat exchange persistence
        currentChatExchangeIds,
        getCurrentChatExchangeId,
        setCurrentChatExchangeId,
        clearCurrentChatExchangeId,
        // Revision state
        revisionViewMode,
        revisions,
        selectedRevision,
        previousRevisionContent,
        isNewestRevision,
        isOldestRevision,
        isLoadingRevisions,
        isLoadingRevision,
        isReverting,
        showRevisions,
        revisionCount,
        hasRevisions,
        // Revision actions
        loadRevisions,
        loadRevision,
        restoreRevision,
        toggleRevisions,
        clearSelectedRevision,
        $reset,
    };
});
