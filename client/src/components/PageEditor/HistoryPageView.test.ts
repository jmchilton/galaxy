import { createTestingPinia } from "@pinia/testing";
import { getFakeRegisteredUser } from "@tests/test-data";
import { getLocalVue } from "@tests/vitest/helpers";
import { mount, shallowMount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { createPinia, type Pinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createHistoryPage, fetchHistoryPage, fetchHistoryPages, type HistoryPageDetails } from "@/api/pages";
import { Toast } from "@/composables/toast";
import { usePageEditorStore } from "@/stores/pageEditorStore";
import { useUserStore } from "@/stores/userStore";

import HistoryPageList from "./HistoryPageList.vue";
import HistoryPageView from "./HistoryPageView.vue";
import PageEditorView from "./PageEditorView.vue";

const { editorMounted } = vi.hoisted(() => ({ editorMounted: vi.fn() }));
vi.mock("@/components/Markdown/MarkdownEditor.vue", () => ({
    default: {
        props: ["markdownText"],
        mounted: editorMounted,
        render(this: any, h: any) {
            return h("textarea", {
                domProps: { value: this.markdownText },
                on: { input: (event: any) => this.$emit("update", event.target.value) },
            });
        },
    },
}));

vi.mock("@/components/Markdown/Markdown.vue", () => ({ default: { render: () => null } }));

vi.mock("@/api/pages", async (importOriginal) => ({
    ...((await importOriginal()) as Record<string, unknown>),
    createHistoryPage: vi.fn(),
    fetchHistoryPage: vi.fn(),
    fetchHistoryPages: vi.fn(),
}));

vi.mock("@/composables/config", () => ({
    useConfig: vi.fn(() => ({
        config: { value: { llm_api_configured: true } },
        isConfigLoaded: { value: true },
    })),
}));

const mockPush = vi.fn().mockResolvedValue(undefined);
const mockCurrentRoute = { fullPath: "/start" };
vi.mock("vue-router/composables", () => ({
    useRouter: vi.fn(() => ({
        push: mockPush,
        currentRoute: mockCurrentRoute,
    })),
    useRoute: vi.fn(() => ({
        params: {},
    })),
    onBeforeRouteLeave: vi.fn(),
    onBeforeRouteUpdate: vi.fn(),
}));

const mockPushToFrameOrPage = vi.fn();
vi.mock("@/composables/windowAwareNavigation", async (importOriginal) => ({
    ...((await importOriginal()) as Record<string, unknown>),
    useWindowAwareNavigation: vi.fn(() => ({
        pushToFrameOrPage: mockPushToFrameOrPage,
    })),
}));

vi.mock("@/composables/confirmDialog.js", () => ({
    useConfirmDialog: vi.fn(() => ({
        confirm: vi.fn().mockResolvedValue(true),
    })),
}));

vi.mock("@/stores/historyStore", () => ({
    useHistoryStore: vi.fn(() => ({
        getHistoryById: vi.fn((id: string) => {
            if (id === "history-1") {
                return { id: "history-1", name: "Test History" };
            }
            return undefined;
        }),
    })),
}));

const mockGalaxyInstance = { frame: { active: false } };
vi.mock("@/app", () => ({
    getGalaxyInstance: vi.fn(() => mockGalaxyInstance),
}));

const localVue = getLocalVue();

const HISTORY_ID = "history-1";
const PAGE_ID = "page-1";

const SELECTORS = {
    INFO_ALERT: "balert-stub[variant='info']",
    ERROR_ALERT: "balert-stub[variant='danger']",
} as const;

let pinia: Pinia;

function mountComponent(propsData: { historyId: string; pageId?: string; displayOnly?: boolean }) {
    return shallowMount(HistoryPageView as object, {
        localVue,
        propsData,
        pinia,
    });
}

function setupListViewStore(pages: any[] = []) {
    const store = usePageEditorStore();
    store.isLoadingList = false;
    store.error = null;
    store.pages = pages as any;
    return store;
}

describe("HistoryPageView", () => {
    beforeEach(() => {
        pinia = createTestingPinia({ createSpy: vi.fn });
        vi.clearAllMocks();
        mockPushToFrameOrPage.mockReset();
        mockCurrentRoute.fullPath = "/start";
    });

    afterEach(() => {
        vi.restoreAllMocks();
    });

    describe("Loading state", () => {
        it("shows loading alert when isLoadingList is true", async () => {
            const store = usePageEditorStore();
            store.isLoadingList = true;
            const wrapper = mountComponent({ historyId: HISTORY_ID });
            await flushPromises();

            const alerts = wrapper.findAll(SELECTORS.INFO_ALERT);
            const loadingAlert = alerts.wrappers.find((w) => w.text().includes("Loading galaxy notebooks"));
            expect(loadingAlert).toBeTruthy();
        });
    });

    describe("Error state", () => {
        it("shows error alert when store.error is set", async () => {
            const store = usePageEditorStore();
            store.isLoadingList = false;
            store.error = "Something went wrong";
            const wrapper = mountComponent({ historyId: HISTORY_ID });
            await flushPromises();

            const errorAlert = wrapper.find(SELECTORS.ERROR_ALERT);
            expect(errorAlert.exists()).toBe(true);
            expect(errorAlert.text()).toContain("Something went wrong");
        });

        it.each([false, true])(
            "leaves the alert to PageEditorView for a single page (displayOnly: %s)",
            async (displayOnly) => {
                const store = usePageEditorStore();
                store.isLoadingList = false;
                store.error = "Save failed";
                const wrapper = mountComponent({ historyId: HISTORY_ID, pageId: PAGE_ID, displayOnly });
                await flushPromises();

                expect(wrapper.find(SELECTORS.ERROR_ALERT).exists()).toBe(false);
                expect(wrapper.findComponent(PageEditorView).exists()).toBe(true);
            },
        );
    });

    describe("List view (no pageId)", () => {
        it("shows HistoryPageList when no pageId and not loading/error", async () => {
            setupListViewStore();
            const wrapper = mountComponent({ historyId: HISTORY_ID });
            await flushPromises();

            expect(wrapper.findComponent(HistoryPageList).exists()).toBe(true);
        });

        it("passes store.pages to HistoryPageList", async () => {
            const fakePages = [
                { id: "nb-1", history_id: HISTORY_ID, title: "NB1", deleted: false, create_time: "", update_time: "" },
            ];
            setupListViewStore(fakePages);
            const wrapper = mountComponent({ historyId: HISTORY_ID });
            await flushPromises();

            const list = wrapper.findComponent(HistoryPageList);
            expect(list.props("pages")).toEqual(fakePages);
        });
    });

    describe("With the real store and PageEditorView", () => {
        const STORED_PAGE = {
            id: PAGE_ID,
            history_id: HISTORY_ID,
            title: "NB",
            content_editor: "stored text",
            username: "me",
            deleted: false,
        } as HistoryPageDetails;

        /** Lets the oldest unanswered page request through. */
        let answerPage: (page?: HistoryPageDetails) => Promise<void>;

        beforeEach(() => {
            pinia = createPinia();
            const pending: Array<(page: HistoryPageDetails) => void> = [];
            vi.mocked(fetchHistoryPages).mockResolvedValue([STORED_PAGE]);
            vi.mocked(fetchHistoryPage).mockImplementation(() => new Promise((resolve) => pending.push(resolve)));
            answerPage = async (page = STORED_PAGE) => {
                pending.shift()?.(page);
                await flushPromises();
            };
        });

        async function openPage(propsData: { displayOnly?: boolean; invocationId?: string } = {}) {
            const wrapper = mount(HistoryPageView as object, {
                localVue,
                propsData: { historyId: HISTORY_ID, pageId: PAGE_ID, ...propsData },
                pinia,
            });
            useUserStore(pinia).currentUser = getFakeRegisteredUser({ username: "me" });
            await flushPromises();
            return wrapper;
        }

        function editorText(wrapper: Awaited<ReturnType<typeof openPage>>) {
            return (wrapper.find("textarea").element as HTMLTextAreaElement).value;
        }

        it("fetches the page once and keeps text typed right after it appears", async () => {
            const wrapper = await openPage();
            await answerPage();
            expect(editorText(wrapper)).toBe("stored text");

            await wrapper.find("textarea").setValue("stored text, typed early");
            await answerPage();

            expect(editorText(wrapper)).toBe("stored text, typed early");
            expect(usePageEditorStore(pinia).isDirty).toBe(true);
            expect(fetchHistoryPage).toHaveBeenCalledTimes(1);
        });

        it("mounts the editor once, with its own answer, when switching over from the display-only view", async () => {
            // Keyed like the app's router-view: the new view renders before the old one is destroyed
            const routerView = {
                props: ["displayOnly"],
                render(this: any, h: any) {
                    const props = { historyId: HISTORY_ID, pageId: PAGE_ID, displayOnly: this.displayOnly };
                    return h(HistoryPageView, { key: String(this.displayOnly), props });
                },
            };
            const wrapper = mount(routerView as object, { localVue, propsData: { displayOnly: true }, pinia });
            useUserStore(pinia).currentUser = getFakeRegisteredUser({ username: "me" });
            await flushPromises();
            await answerPage();

            await wrapper.setProps({ displayOnly: false });
            await flushPromises();
            expect(editorMounted).not.toHaveBeenCalled();

            await answerPage({ ...STORED_PAGE, content_editor: "newer text" });
            expect(editorText(wrapper)).toBe("newer text");
            expect(editorMounted).toHaveBeenCalledTimes(1);
        });

        it.each([
            ["edit", false],
            ["display-only", true],
        ])("copies someone else's page into the history and invocation of its %s view", async (_view, displayOnly) => {
            vi.mocked(createHistoryPage).mockResolvedValue({ ...STORED_PAGE, id: "copy-1" });
            const wrapper = await openPage({ invocationId: "invocation-1", displayOnly });
            await answerPage({ ...STORED_PAGE, username: "someone-else" });

            // What the history panel's notebook button does; with the window manager on, this view stays open
            await usePageEditorStore(pinia).resolveCurrentPage("history-2");
            await wrapper.find("[data-description='page edit button']").trigger("click");
            await flushPromises();

            expect(createHistoryPage).toHaveBeenCalledTimes(1);
            expect(createHistoryPage).toHaveBeenCalledWith(
                expect.objectContaining({
                    history_id: HISTORY_ID,
                    invocation_id: "invocation-1",
                    content: "stored text",
                }),
            );
            expect(mockPush).toHaveBeenCalledWith(`/histories/${HISTORY_ID}/pages/copy-1?invocation_id=invocation-1`);
        });

        describe("when the user has moved on before a copy was made", () => {
            /** Clicks Edit on someone else's page, leaves, and only then lets the request finish. */
            async function copyAndLeave(finish: () => HistoryPageDetails) {
                vi.mocked(createHistoryPage).mockImplementation(async () => {
                    wrapper.destroy();
                    mockCurrentRoute.fullPath = "/elsewhere";
                    return finish();
                });
                const wrapper = await openPage();
                await answerPage({ ...STORED_PAGE, username: "someone-else" });
                await wrapper.find("[data-description='page edit button']").trigger("click");
                await flushPromises();
                expect(createHistoryPage).toHaveBeenCalledTimes(1);
            }

            it("offers a link to the copy", async () => {
                const toast = vi.spyOn(Toast, "success");
                await copyAndLeave(() => ({ ...STORED_PAGE, id: "copy-1" }));

                expect(mockPush).not.toHaveBeenCalled();
                expect(toast).toHaveBeenCalledWith(
                    expect.any(String),
                    "Your copy of the Galaxy Notebook is ready",
                    `/histories/${HISTORY_ID}/pages/copy-1`,
                );
            });

            it("reports a failure without marking the page open now", async () => {
                const toast = vi.spyOn(Toast, "error");
                await copyAndLeave(() => {
                    throw new Error("no more pages");
                });

                expect(toast).toHaveBeenCalledWith("no more pages", "Failed to copy Galaxy Notebook");
                expect(usePageEditorStore(pinia).error).toBeNull();
            });
        });
    });

    describe("Navigation/Events", () => {
        it("edit emit from list navigates to page edit URL", async () => {
            setupListViewStore([{ id: "nb-1", history_id: HISTORY_ID, title: "NB1" }]);
            const wrapper = mountComponent({ historyId: HISTORY_ID });
            await flushPromises();

            const list = wrapper.findComponent(HistoryPageList);
            list.vm.$emit("edit", "nb-1");
            await wrapper.vm.$nextTick();

            expect(mockPush).toHaveBeenCalledWith(`/histories/${HISTORY_ID}/pages/nb-1`);
        });

        it("handleCreate calls store.createPage and navigates on success", async () => {
            const store = setupListViewStore();
            vi.mocked(store.createPage).mockResolvedValue({
                id: "new-page",
                history_id: HISTORY_ID,
                title: "Untitled Page",
                content: "",
            } as any);
            const wrapper = mountComponent({ historyId: HISTORY_ID });
            await flushPromises();

            const list = wrapper.findComponent(HistoryPageList);
            list.vm.$emit("create");
            await flushPromises();

            expect(store.createPage).toHaveBeenCalledWith({ historyId: HISTORY_ID, invocationId: undefined });
            expect(mockPush).toHaveBeenCalledWith(`/histories/${HISTORY_ID}/pages/new-page`);
        });

        it("says so when creating a page fails", async () => {
            const toast = vi.spyOn(Toast, "error");
            const store = setupListViewStore();
            vi.mocked(store.createPage).mockRejectedValue(new Error("no more pages"));
            const wrapper = mountComponent({ historyId: HISTORY_ID });
            await flushPromises();

            wrapper.findComponent(HistoryPageList).vm.$emit("create");
            await flushPromises();

            expect(toast).toHaveBeenCalledWith("no more pages", "Failed to create galaxy notebook");
            expect(mockPush).not.toHaveBeenCalled();
        });

        it("offers a link to a new page when the user has moved on before it was created", async () => {
            const toast = vi.spyOn(Toast, "success");
            const store = setupListViewStore();
            vi.mocked(store.createPage).mockImplementation(async () => {
                mockCurrentRoute.fullPath = "/elsewhere";
                return { id: "new-page" } as HistoryPageDetails;
            });
            const wrapper = mountComponent({ historyId: HISTORY_ID });
            await flushPromises();

            wrapper.findComponent(HistoryPageList).vm.$emit("create");
            await flushPromises();

            expect(mockPush).not.toHaveBeenCalled();
            expect(toast).toHaveBeenCalledWith(
                expect.any(String),
                "Your new Galaxy Notebook is ready",
                `/histories/${HISTORY_ID}/pages/new-page`,
            );
        });

        it("view emit from list navigates to displayOnly URL via pushToFrameOrPage", async () => {
            setupListViewStore([{ id: "nb-1", history_id: HISTORY_ID, title: "NB1" }]);
            const wrapper = mountComponent({ historyId: HISTORY_ID });
            await flushPromises();

            const list = wrapper.findComponent(HistoryPageList);
            list.vm.$emit("view", "nb-1");
            await wrapper.vm.$nextTick();

            expect(mockPushToFrameOrPage).toHaveBeenCalledWith(
                expect.objectContaining({
                    inlineUrl: `/histories/${HISTORY_ID}/pages/nb-1?displayOnly=true`,
                }),
            );
        });
    });

    describe("Window Manager integration", () => {
        afterEach(() => {
            mockGalaxyInstance.frame.active = false;
        });

        it("view emit opens in WinBox when WM is active", async () => {
            mockGalaxyInstance.frame.active = true;
            setupListViewStore([{ id: "nb-1", history_id: HISTORY_ID, title: "NB1" }]);
            const wrapper = mountComponent({ historyId: HISTORY_ID });
            await flushPromises();

            const list = wrapper.findComponent(HistoryPageList);
            list.vm.$emit("view", "nb-1");
            await wrapper.vm.$nextTick();

            expect(mockPushToFrameOrPage).toHaveBeenCalledWith(
                expect.objectContaining({
                    inlineUrl: `/histories/${HISTORY_ID}/pages/nb-1?displayOnly=true`,
                    title: "Galaxy Notebook: NB1",
                }),
            );
        });
    });

    describe("Lifecycle", () => {
        it("calls store.loadPages on mount", async () => {
            const store = usePageEditorStore();
            mountComponent({ historyId: HISTORY_ID });
            await flushPromises();

            expect(store.loadPages).toHaveBeenCalledWith(HISTORY_ID, undefined);
        });

        it.each([false, true])("does not load the list for a single page (displayOnly: %s)", async (displayOnly) => {
            const store = usePageEditorStore();
            mountComponent({ historyId: HISTORY_ID, pageId: PAGE_ID, displayOnly });
            await flushPromises();

            expect(store.loadPages).not.toHaveBeenCalled();
        });

        it("calls store.$reset on unmount", async () => {
            const store = usePageEditorStore();
            const wrapper = mountComponent({ historyId: HISTORY_ID });
            await flushPromises();

            wrapper.destroy();
            expect(store.$reset).toHaveBeenCalled();
        });
    });
});
