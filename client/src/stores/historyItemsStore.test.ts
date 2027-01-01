import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { computed } from "vue";

import type { HistoryItemSummary } from "@/api";
import { useHistoryItemsStore } from "@/stores/historyItemsStore";
import { urlData } from "@/utils/url";

vi.mock("@/utils/url", () => ({ urlData: vi.fn() }));

const totalsByHistory: Record<string, number> = { "history-a": 19, "history-b": 12 };

describe("useHistoryItemsStore", () => {
    beforeEach(() => {
        setActivePinia(createPinia());
        vi.mocked(urlData).mockImplementation(async ({ url }: { url: string }) => {
            const historyId = Object.keys(totalsByHistory).find((id) => url.includes(`/histories/${id}/`));
            return { stats: { total_matches: totalsByHistory[historyId as string] }, contents: [] };
        });
    });

    it("keeps the total match count of each history separate", async () => {
        const store = useHistoryItemsStore();

        await store.fetchHistoryItems("history-a", "", 0);
        await store.fetchHistoryItems("history-b", "", 0);

        expect(store.getTotalMatchesCount("history-a")).toBe(19);
        expect(store.getTotalMatchesCount("history-b")).toBe(12);
    });

    it("has no total match count for a history that was never loaded", () => {
        const store = useHistoryItemsStore();

        expect(store.getTotalMatchesCount("history-a")).toBeUndefined();
    });

    describe("items with the same number", () => {
        const original = { id: "original", hid: 1, deleted: false, create_time: "2027-01-01T10:00:00" };
        const later = { id: "later", hid: 1, deleted: false, create_time: "2027-01-01T11:00:00" };
        const last = { id: "last", hid: 1, deleted: false, create_time: "2027-01-01T12:00:00" };

        function shownAfter(...payloads: object[][]) {
            const store = useHistoryItemsStore();
            payloads.forEach((payload) => store.saveHistoryItems("history-a", payload as HistoryItemSummary[]));
            return store
                .getHistoryItems("history-a", "")
                .map((item) => [item.id, item.sub_items?.map((subItem) => subItem.id)]);
        }

        it.each([
            ["in the order of their age", [{ ...original, visible: false }, later]],
            ["in the reverse order", [later, { ...original, visible: false }]],
        ])("shows the visible item above a hidden one that it replaced, %s", (_order, items) => {
            const visible = items.map((item) => ({ visible: true, ...item }));
            expect(shownAfter([{ ...original, visible: true }], visible)).toEqual([["later", ["original"]]]);
        });

        it("updates a converted item below the original", () => {
            const converted = { ...later, visible: false, state: "queued" };
            shownAfter([{ ...original, visible: true, state: "ok" }], [converted], [{ ...converted, state: "ok" }]);
            const [item] = useHistoryItemsStore().getHistoryItems("history-a", "");
            expect(item?.id).toBe("original");
            expect(item?.sub_items).toEqual([expect.objectContaining({ id: "later", state: "ok" })]);
        });

        it("keeps the list if the same items come again", () => {
            const items = () => [
                { ...original, visible: true },
                { ...later, visible: false },
            ];
            shownAfter(items());
            const list = computed(() => useHistoryItemsStore().getHistoryItems("history-a", ""));
            const before = list.value;
            shownAfter(items());
            expect(list.value).toBe(before);
        });

        it("shows the last of several replacements", () => {
            const first = { ...later, visible: true, state: "error" };
            expect(
                shownAfter(
                    [{ ...original, visible: true }],
                    [first, { ...original, visible: false }],
                    [
                        { ...last, visible: true },
                        { ...first, visible: false },
                    ],
                ),
            ).toEqual([["last", ["later", "original"]]]);
        });
    });
});
