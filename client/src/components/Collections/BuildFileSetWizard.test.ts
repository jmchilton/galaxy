import { createTestingPinia } from "@pinia/testing";
import { getLocalVue, withPlugins } from "@tests/vitest/helpers";
import { mount, type VueWrapper } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useServerMock } from "@/api/client/__mocks__";

import type { ParsedFetchWorkbook } from "./wizard/types";

import BuildFileSetWizard from "./BuildFileSetWizard.vue";

const { server, http } = useServerMock();

const URL_COLUMN = { type: "url", title: "URI", type_index: 0 } as const;
const DATASETS: ParsedFetchWorkbook = {
    workbook_type: "datasets",
    columns: [URL_COLUMN],
    rows: [{ url: "https://example.org/a.fastq" }],
    parse_log: [],
};
const COLLECTION: ParsedFetchWorkbook = {
    workbook_type: "collection",
    collection_type: "list",
    columns: [URL_COLUMN, { type: "list_identifiers", title: "List Identifier", type_index: 0 }],
    rows: [{ url: "https://example.org/a.fastq", list_identifiers: "a" }],
    parse_log: [],
};

function mountWizard() {
    return mount(BuildFileSetWizard as object, {
        props: { fileSourcesConfigured: false, mode: "standalone" },
        global: withPlugins(getLocalVue(), createTestingPinia({ createSpy: vi.fn })),
    });
}

/** Upload a workbook with the shortcut in the title. Without `parsed`, the server refuses it. */
async function uploadWorkbook(wrapper: VueWrapper, parsed?: ParsedFetchWorkbook) {
    server.use(
        http.post("/api/tools/fetch/workbook/parse", ({ response }) =>
            parsed
                ? response(200).json(parsed)
                : response("4XX").json({ err_msg: "No links.", err_code: 400008 }, { status: 400 }),
        ),
    );
    const fileInput = wrapper.get<HTMLInputElement>('[data-description="workbook shortcut file input"]');
    Object.defineProperty(fileInput.element, "files", { value: [new File(["x"], "a.xlsx")], configurable: true });
    await fileInput.trigger("change");
}

function importIsDisabled(wrapper: VueWrapper) {
    return wrapper.get(".wizard-actions .btn-primary").attributes("disabled") !== undefined;
}

describe("BuildFileSetWizard", () => {
    beforeEach(() => {
        server.use(
            http.get("/api/datatypes", ({ response }) => response(200).json([])),
            http.get("/api/genomes", ({ response }) => response(200).json([])),
        );
    });

    it("opens the file browser when the workbook upload icon in the title is clicked", async () => {
        const wrapper = mountWizard();
        const fileInput = wrapper.get<HTMLInputElement>('[data-description="workbook shortcut file input"]');
        const openFileBrowser = vi.spyOn(fileInput.element, "click").mockImplementation(() => {});

        await wrapper.get("svg.workbook-upload-helper").trigger("click");

        expect(openFileBrowser).toHaveBeenCalledTimes(1);
    });

    it("waits for the name of a collection again after going back", async () => {
        const wrapper = mountWizard();
        await uploadWorkbook(wrapper, COLLECTION);
        const nameInput = await vi.waitFor(() => wrapper.get("input.collection-name"));
        await nameInput.setValue("my list");
        expect(importIsDisabled(wrapper)).toBe(false);

        await wrapper.get(".go-back-btn").trigger("click");
        await wrapper.get(".go-next-btn").trigger("click");
        expect(wrapper.get<HTMLInputElement>("input.collection-name").element.value).toBe("");
        expect(importIsDisabled(wrapper)).toBe(true);
    });

    it("drops the message of a refused workbook when the next one is read", async () => {
        const wrapper = mountWizard();
        await uploadWorkbook(wrapper);
        await vi.waitFor(() => expect(wrapper.get(".alert-danger").text()).toContain("No links."));

        await uploadWorkbook(wrapper, DATASETS);
        await vi.waitFor(() => wrapper.get(".rule-collection-creator"));
        expect(wrapper.find(".alert-danger").exists()).toBe(false);
    });
});
