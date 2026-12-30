import { getLocalVue } from "@tests/vitest/helpers";
import { shallowMount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { createPinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { createHistoryPage, type HistoryPageDetails } from "@/api/pages";
import { Toast } from "@/composables/toast";

import InvocationReport from "./InvocationReport.vue";
import Markdown from "@/components/Markdown/Markdown.vue";

vi.mock("@/api/invocations", () => ({
    fetchInvocationReport: vi.fn().mockResolvedValue({ title: "Runtime", invocation_markdown: "runtime report" }),
}));

vi.mock("@/api/pages", async (importOriginal) => ({
    ...((await importOriginal()) as Record<string, unknown>),
    createHistoryPage: vi.fn(),
    fetchHistoryPages: vi.fn().mockResolvedValue([]),
}));

vi.mock("@/composables/config", () => ({
    useConfig: vi.fn(() => ({ config: { value: {} }, isConfigLoaded: { value: true } })),
}));

vi.mock("@/composables/confirmDialog.js", () => ({
    useConfirmDialog: vi.fn(() => ({ confirm: vi.fn().mockResolvedValue(true) })),
}));

const { mockRouter } = vi.hoisted(() => ({
    mockRouter: {
        push: vi.fn().mockResolvedValue(undefined),
        currentRoute: { fullPath: "/start" },
    },
}));
vi.mock("vue-router/composables", () => ({ useRouter: () => mockRouter }));

const CREATED = { id: "new-report", title: "Runtime Invocation Report" } as HistoryPageDetails;

async function clickEdit(propsData: { historyId?: string } = { historyId: "history-1" }) {
    const wrapper = shallowMount(InvocationReport as object, {
        localVue: getLocalVue(),
        propsData: { invocationId: "invocation-1", ...propsData },
        pinia: createPinia(),
    });
    await flushPromises();
    wrapper.findComponent(Markdown).vm.$emit("onEdit");
    await flushPromises();
    return wrapper;
}

describe("InvocationReport", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(createHistoryPage).mockReset();
        mockRouter.currentRoute.fullPath = "/start";
    });

    it("Edit creates a report for the invocation and opens it in the editor", async () => {
        vi.mocked(createHistoryPage).mockResolvedValue(CREATED);
        await clickEdit();

        expect(createHistoryPage).toHaveBeenCalledWith(
            expect.objectContaining({ history_id: "history-1", invocation_id: "invocation-1" }),
        );
        expect(mockRouter.push).toHaveBeenCalledTimes(1);
        expect(mockRouter.push).toHaveBeenCalledWith(
            "/histories/history-1/pages/new-report?invocation_id=invocation-1",
        );
    });

    it("offers a link to the new report when the user has moved on before it was created", async () => {
        const toast = vi.spyOn(Toast, "success");
        vi.mocked(createHistoryPage).mockImplementation(async () => {
            mockRouter.currentRoute.fullPath = "/elsewhere";
            return CREATED;
        });
        await clickEdit();

        expect(mockRouter.push).not.toHaveBeenCalled();
        expect(toast).toHaveBeenCalledWith(
            expect.any(String),
            "Your new Invocation Report is ready",
            "/histories/history-1/pages/new-report?invocation_id=invocation-1",
        );
    });

    it("Edit opens the create form when the invocation's history isn't known", async () => {
        await clickEdit({});

        expect(createHistoryPage).not.toHaveBeenCalled();
        expect(mockRouter.push).toHaveBeenCalledWith("/pages/create?invocation_id=invocation-1");
    });

    it("stays on the report and says so when creating one fails", async () => {
        const toast = vi.spyOn(Toast, "error");
        vi.mocked(createHistoryPage).mockRejectedValue(new Error("no more pages"));
        await clickEdit();

        expect(toast).toHaveBeenCalledWith("no more pages", expect.any(String));
        expect(mockRouter.push).not.toHaveBeenCalled();
    });

    it("disables Edit while the report is being created", async () => {
        let finish = (_page: HistoryPageDetails) => {};
        vi.mocked(createHistoryPage).mockImplementation(() => new Promise((resolve) => (finish = resolve)));
        const wrapper = await clickEdit();
        expect(wrapper.findComponent(Markdown).props("editButtonConfig").disabled).toBe(true);

        finish(CREATED);
        await flushPromises();
        expect(wrapper.findComponent(Markdown).props("editButtonConfig").disabled).toBe(false);
    });
});
