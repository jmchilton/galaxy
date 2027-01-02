import { describe, expect, it } from "vitest";

import { HttpResponse, useServerMock } from "@/api/client/__mocks__";

import type { DataInput } from "./chosenItems";
import { loadHistoryOptions } from "./historyOptions";

const { server, http } = useServerMock();

const LIST = { collection_type: "list", elements_states: { ok: 2 } };
const PAIR = { collection_type: "paired", elements_states: { ok: 2 } };
const FAILED_LIST = { collection_type: "list", elements_states: { ok: 1, error: 1 } };

/** Loads options from a history with these collections, and returns how many requests it took */
async function load(
    collections: object[],
    input: DataInput,
    page: { offset?: number; limit: number; search?: string },
    beforeAnswer?: () => Promise<void>,
) {
    const items = collections.map((collection, i) => ({
        id: `c${i}`,
        hid: i,
        name: `collection ${i}`,
        history_content_type: "dataset_collection",
        populated_state: "ok",
        elements_datatypes: ["txt"],
        tags: [],
        ...collection,
    }));
    let requests = 0;
    server.use(
        http.untyped.get("/api/histories/history/contents", async ({ request }) => {
            await beforeAnswer?.();
            requests++;
            const query = new URL(request.url).searchParams;
            const offset = Number(query.get("offset"));
            return HttpResponse.json(items.slice(offset, offset + Number(query.get("limit"))));
        }),
    );
    await loadHistoryOptions("history", input, "hdca", page);
    return requests;
}

function createInput(): DataInput {
    return { type: "data_collection", collection_types: ["list"], options: { hdca: [] } };
}

describe("loadHistoryOptions", () => {
    it("adds only the collections that the input takes", async () => {
        const input = createInput();
        await load([LIST, PAIR, FAILED_LIST, LIST], input, { limit: 4 });
        expect(input.options!.hdca!.map(({ id }) => id)).toEqual(["c0", "c3"]);
        expect(input.options_meta!.hdca).toEqual({ offset: 0, limit: 4, has_more: true });
        await load([LIST, PAIR, FAILED_LIST, LIST, LIST], input, { offset: 4, limit: 4 });
        expect(input.options!.hdca!.map(({ id }) => id)).toEqual(["c0", "c3", "c4"]);
        expect(input.options_meta!.hdca).toMatchObject({ has_more: false });
    });

    it("reads on until half a page fits, but not the whole history", async () => {
        const input = createInput();
        expect(await load([LIST, PAIR, PAIR, PAIR, LIST, PAIR, PAIR, PAIR, LIST], input, { limit: 4 })).toBe(2);
        expect(input.options!.hdca!.map(({ id }) => id)).toEqual(["c0", "c4"]);
        // The next page starts after the ones that were read.
        expect(input.options_meta!.hdca).toEqual({ offset: 4, limit: 4, has_more: true });
        expect(await load(Array(100).fill(PAIR), input, { limit: 1 })).toBe(10);
        expect(input.options_meta!.hdca).toEqual({ offset: 9, limit: 1, has_more: true });
    });

    it("ignores the answer to an older search", async () => {
        const input = createInput();
        let newer: Promise<number> | undefined;
        await load([LIST], input, { limit: 2, search: "older" }, async () => {
            newer ??= load([LIST, LIST, LIST], input, { limit: 2, search: "newer" });
            await newer;
        });
        expect(input.options_meta!.hdca).toEqual({ offset: 0, limit: 2, has_more: true });
    });
});
