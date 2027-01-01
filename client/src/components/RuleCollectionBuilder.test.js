import { createTestingPinia } from "@pinia/testing";
import { getLocalVue, withPlugins } from "@tests/vitest/helpers";
import { mockFetchImports } from "@tests/vitest/mockFetchImport";
import { enableAutoUnmount, mount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useServerMock } from "@/api/client/__mocks__";

import RuleCollectionBuilder, { UI_ONLY_RULE_KEYS } from "./RuleCollectionBuilder.vue";

// A rule and a mapping entry, each polluted with all six UI-only keys plus real DSL keys.
function leakedModel() {
    return {
        rules: [
            {
                type: "add_column_metadata",
                value: "identifier0",
                collapsible_value: { __class__: "RuntimeValue" },
                connectable: true,
                is_workflow: false,
                editing: true,
                error: null,
                warn: "some warning",
            },
        ],
        mapping: [
            {
                type: "list_identifiers",
                columns: [1],
                collapsible_value: { __class__: "RuntimeValue" },
                connectable: true,
                is_workflow: false,
                editing: false,
                error: null,
                warn: null,
            },
        ],
    };
}

// resetSource builds the canonical serialization (ruleSourceJson -> tool_state / saved
// sessions, ruleSource -> view-source + localStorage). Exercise it directly against a
// minimal context to avoid rendering the (unrelated, render-brittle) full component.
const resetSource = RuleCollectionBuilder.methods.resetSource;

// A form that is left mounted keeps polling its job during later tests.
enableAutoUnmount(afterEach);

describe("RuleCollectionBuilder.resetSource serialization", () => {
    it("strips UI-only keys from the serialized output while leaving the live model intact", () => {
        const model = leakedModel();
        const ctx = {
            rules: model.rules,
            mapping: model.mapping,
            exisistingDatasets: true, // skip extension/genome handling
        };

        resetSource.call(ctx);

        // Serialized object (-> tool_state / saved sessions) carries only DSL keys.
        const serializedRule = ctx.ruleSourceJson.rules[0];
        const serializedMapping = ctx.ruleSourceJson.mapping[0];
        for (const key of UI_ONLY_RULE_KEYS) {
            expect(serializedRule).not.toHaveProperty(key);
            expect(serializedMapping).not.toHaveProperty(key);
        }
        expect(serializedRule).toEqual({ type: "add_column_metadata", value: "identifier0" });
        expect(serializedMapping).toEqual({ type: "list_identifiers", columns: [1] });

        // The string form (-> view-source panel + localStorage) is scrubbed too.
        const parsed = JSON.parse(ctx.ruleSource);
        expect(parsed.rules[0]).toEqual({ type: "add_column_metadata", value: "identifier0" });
        expect(parsed.mapping[0]).toEqual({ type: "list_identifiers", columns: [1] });

        // The live model keeps validation/edit state so the builder UI still renders it.
        expect(ctx.rules[0].warn).toBe("some warning");
        expect(ctx.rules[0].editing).toBe(true);
        expect(ctx.rules[0]).toHaveProperty("collapsible_value");
        expect(ctx.mapping[0]).toHaveProperty("error");
    });
});

// The group-count watcher guards against a count below one. Vue hands a watcher
// (newValue, oldValue), so reading the guard off the wrong parameter clamps on the
// value the field just left rather than the one it just took.
const groupCountWatcher = RuleCollectionBuilder.watch.addColumnRegexGroupCount;

describe("RuleCollectionBuilder add-column-regex group count", () => {
    it("keeps a count typed into a field that was emptied first", () => {
        const ctx = { addColumnRegexGroupCount: "2" };
        groupCountWatcher.call(ctx, "2", "");
        expect(ctx.addColumnRegexGroupCount).toBe("2");
    });

    it("leaves an emptied field alone so the next digit replaces it", () => {
        const ctx = { addColumnRegexGroupCount: "" };
        groupCountWatcher.call(ctx, "", 1);
        expect(ctx.addColumnRegexGroupCount).toBe("");
    });

    it("raises a below-minimum count to one", () => {
        const ctx = { addColumnRegexGroupCount: 0 };
        groupCountWatcher.call(ctx, 0, 2);
        expect(ctx.addColumnRegexGroupCount).toBe(1);
    });
});

describe("RuleCollectionBuilder import", () => {
    const serverMock = useServerMock();

    beforeEach(() => {
        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
        const { server, http } = serverMock;
        server.use(
            http.get("/api/genomes", ({ response }) => response(200).json([])),
            http.get("/api/datatypes", ({ response }) => response(200).json([])),
        );
    });

    afterEach(() => {
        vi.useRealTimers();
    });

    function dataset(hid) {
        const item = { id: `hda-${hid}`, hid, name: `${hid}.txt`, history_content_type: "dataset", state: "ok" };
        return { ...item, creating_job: "job-1" };
    }

    /** Mounts the builder on two URLs and imports them as datasets. */
    async function mountAndImport() {
        const pinia = createTestingPinia({
            createSpy: vi.fn,
            stubActions: false,
            initialState: {
                historyStore: {
                    storedCurrentHistoryId: "history-1",
                    storedHistories: { "history-1": { id: "history-1" } },
                },
            },
        });
        setActivePinia(pinia);
        const wrapper = mount(RuleCollectionBuilder, {
            props: {
                elementsType: "raw",
                importType: "datasets",
                initialElements: [
                    ["https://example.org/1.txt", "1.txt"],
                    ["https://example.org/2.txt", "2.txt"],
                ],
                initialMapping: [
                    { type: "url", columns: [0] },
                    { type: "name", columns: [1] },
                ],
                mode: "wizard",
                gridImplementation: "ag",
            },
            global: { ...withPlugins(getLocalVue(), pinia), stubs: { RuleGrid: true } },
        });
        await flushPromises();
        await wrapper.vm.attemptCreate();
        await flushPromises();
        await vi.advanceTimersByTimeAsync(1000);
        await flushPromises();
        return wrapper;
    }

    it("is done once all datasets are imported", async () => {
        mockFetchImports(serverMock, { items: [dataset(1), dataset(2)] });
        const wrapper = await mountAndImport();
        expect(wrapper.emitted("onCreate")).toHaveLength(1);
    });

    it("waits while the import job is running", async () => {
        mockFetchImports(serverMock, { jobState: "running", items: [dataset(1), dataset(2)] });
        const wrapper = await mountAndImport();
        expect(wrapper.emitted("onCreate")).toBeUndefined();
        expect(wrapper.text()).toContain("Datasets submitted to Galaxy for creation");
        expect(wrapper.emitted("importing")).toEqual([[true]]);
    });

    it("shows that the import job failed", async () => {
        mockFetchImports(serverMock, { jobState: "error" });
        const wrapper = await mountAndImport();
        expect(wrapper.emitted("onCreate")).toBeUndefined();
        expect(wrapper.text()).toContain("Unknown error encountered while running your data import job");
        expect(wrapper.emitted("importing")).toEqual([[true], [false]]);
    });

    it("lists what failed to download although the import job is ok", async () => {
        const failed = { ...dataset(2), state: "error", misc_info: "Failed to fetch url: 504 for 2.txt" };
        mockFetchImports(serverMock, { items: [dataset(1), failed] });
        const wrapper = await mountAndImport();
        expect(wrapper.emitted("onCreate")).toBeUndefined();
        const failures = wrapper.find('[data-description="fetch failures"]').text();
        expect(failures).toContain("Some of the data could not be imported");
        expect(failures).toContain("504 for 2.txt");
        expect(failures).not.toContain("1.txt");
    });

    it("says that it can't check the import, and is done once it can", async () => {
        mockFetchImports(serverMock, { items: [dataset(1), dataset(2)] });
        serverMock.server.use(
            serverMock.http.get(
                "/api/histories/{history_id}/contents",
                ({ response }) => response("5XX").json({ err_msg: "Not now", err_code: 0 }, { status: 522 }),
                { once: true },
            ),
        );
        const wrapper = await mountAndImport();
        expect(wrapper.text()).toContain("Could not check the import, trying again. Not now");
        expect(wrapper.emitted("onCreate")).toBeUndefined();

        await vi.advanceTimersByTimeAsync(3000);
        await flushPromises();
        expect(wrapper.emitted("onCreate")).toHaveLength(1);
    });

    it("gives up when it may not read the job", async () => {
        mockFetchImports(serverMock, { jobState: "running" });
        let jobRequests = 0;
        serverMock.server.use(
            serverMock.http.get("/api/jobs/{job_id}", ({ response }) => {
                jobRequests++;
                return response("4XX").json({ err_msg: "You are not logged in", err_code: 0 }, { status: 403 });
            }),
        );
        const wrapper = await mountAndImport();
        expect(wrapper.text()).toContain("look for the data in your history. You are not logged in");
        expect(wrapper.find('[data-description="dismiss import error"]').exists()).toBe(true);

        const requestsUntilError = jobRequests;
        await vi.advanceTimersByTimeAsync(30000);
        expect(jobRequests).toBe(requestsUntilError);
    });
});
