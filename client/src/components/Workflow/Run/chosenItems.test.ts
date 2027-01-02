import { describe, expect, it } from "vitest";

import { HttpResponse, useServerMock } from "@/api/client/__mocks__";

import { type ChosenItems, pinChosenItems } from "./chosenItems";

const { server, http } = useServerMock();

const DATASET = {
    id: "item",
    hid: 1,
    name: "older",
    history_content_type: "dataset",
    extension: "txt",
    state: "ok",
    deleted: false,
    visible: true,
    tags: [],
};

const LIST = {
    ...DATASET,
    history_content_type: "dataset_collection",
    collection_type: "list",
    populated_state: "ok",
    elements_states: { ok: 2 },
    elements_datatypes: ["txt"],
};

/** Longest request line that gunicorn accepts by default */
const MAX_URL_LENGTH = 4094;

function serveHistory(items: Array<typeof DATASET>) {
    server.use(
        http.untyped.get("/api/histories/history/contents", ({ request }) => {
            const typeIds = new URL(request.url).searchParams.get("qv")!.split(",");
            return request.url.length > MAX_URL_LENGTH
                ? HttpResponse.json({}, { status: 414 })
                : HttpResponse.json(items.filter((i) => typeIds.includes(`${i.history_content_type}-${i.id}`)));
        }),
    );
}

const value = (id: string, src = "hda") => ({ id, src }) as NonNullable<ChosenItems["value"]>["values"][number];

/** Chooses an item for an input that doesn't offer it, and returns the option that the input gets */
async function pinItem(item: typeof DATASET, input: ChosenItems["input"] = {}) {
    serveHistory([item]);
    const src = item.history_content_type === "dataset" ? "hda" : "hdca";
    const type = src === "hda" ? "data" : "data_collection";
    const chosen = { input: { type, ...input }, value: { values: [value(item.id, src)] } };
    expect(await pinChosenItems("history", () => [chosen])).toBe(true);
    expect(chosen.input.missing).toEqual([]);
    expect(chosen.input.pinned![src]).toHaveLength(1);
    return chosen.input.pinned![src]![0]!;
}

describe("pinChosenItems", () => {
    // The server adds the chosen dataset of a tool step to the options, marked with `keep`, if it isn't a match.
    const markedByServer = {
        options: { hda: [{ ...value("item"), name: "item", tags: [], batch: false, keep: true }] },
    };

    it.each<[string, object, ChosenItems["input"]]>([
        ["a dataset", DATASET, { acceptable_extensions: ["txt"] }],
        ["a hidden dataset", { ...DATASET, visible: false }, markedByServer],
        [
            "an unfinished dataset, whose extension can change",
            { ...DATASET, state: "running", extension: "auto" },
            { acceptable_extensions: ["txt"] },
        ],
        ["a list", LIST, { acceptable_extensions: ["txt"], collection_types: ["list"] }],
    ])("offers %s", async (_what, item, input) => {
        const option = await pinItem(item as typeof DATASET, input);
        expect(option).toMatchObject({ id: "item", hid: 1, name: "older" });
        expect(option.unavailable).toBeUndefined();
    });

    it("maps a nested list over an input that takes its inner collections", async () => {
        const nested = { ...LIST, collection_type: "list:paired" };
        const option = await pinItem(nested, { collection_types: ["paired"] });
        expect(option).toMatchObject({ map_over_type: "paired" });
        expect(option.unavailable).toBeUndefined();
    });

    it.each<[string, object, ChosenItems["input"]]>([
        ["Dataset 1 has been deleted", { ...DATASET, deleted: true }, markedByServer],
        ["Dataset 1 has been discarded", { ...DATASET, state: "discarded" }, {}],
        ["Dataset 1 has failed", { ...DATASET, state: "error" }, {}],
        ["Dataset 1 doesn't fit this input", DATASET, { acceptable_extensions: ["bam"] }],
        ["Dataset 1 doesn't fit this input", DATASET, markedByServer],
        ["Collection 1 has been deleted", { ...LIST, deleted: true }, {}],
        ["Collection 1 has datasets that failed", { ...LIST, elements_states: { ok: 1, error: 1 } }, {}],
        ["Collection 1 has failed", { ...LIST, populated_state: "failed" }, {}],
        [
            "Collection 1 doesn't fit this input",
            { ...LIST, elements_datatypes: ["txt", "bam"] },
            { acceptable_extensions: ["txt"] },
        ],
        ["Collection 1 doesn't fit this input", LIST, { collection_types: ["paired"] }],
    ])("says '%s'", async (reason, item, input) => {
        const option = await pinItem(item as typeof DATASET, input);
        expect(option.unavailable).toBe(`${reason}. Please choose another one.`);
    });

    it("takes the server's entry of an item that isn't in the history out of the options", async () => {
        serveHistory([]);
        const chosen: ChosenItems = { input: { ...markedByServer }, value: { values: [value("item")] } };
        await pinChosenItems("history", () => [chosen]);
        expect(chosen.input).toMatchObject({ options: { hda: [] }, missing: [value("item")] });
    });

    it("finds any number of items, and lists those that aren't in the history as missing", async () => {
        // as long as the ids of the server
        const ids = Array.from({ length: 250 }, (_, i) => i.toString(16).padStart(16, "0"));
        serveHistory(ids.slice(1).map((id) => ({ ...DATASET, id })));
        const chosen: ChosenItems = { input: {}, value: { values: ids.map((id) => value(id)) } };
        expect(await pinChosenItems("history", () => [chosen])).toBe(true);
        expect(chosen.input.missing).toMatchObject([value(ids[0]!)]);
        expect(chosen.input.pinned!.hda!.map(({ id }) => id)).toEqual(ids.slice(1));
    });
});
