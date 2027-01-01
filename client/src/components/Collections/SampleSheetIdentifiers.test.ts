import { createTestingPinia } from "@pinia/testing";
import { mount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { getLocalVue } from "tests/jest/helpers";

import { useServerMock } from "@/api/client/__mocks__";
import type { SampleSheetCollectionType } from "@/api/datasetCollections";

import SampleSheetWizard from "./SampleSheetWizard.vue";

jest.mock("ag-grid-vue", () => ({
    AgGridVue: { name: "AgGridVue", props: ["rowData", "columnDefs"], render: () => null },
}));

const { server, http } = useServerMock();

const BASE = "https://example.org";

describe("SampleSheetWizard identifiers", () => {
    beforeEach(() => {
        server.use(
            http.get("/api/configuration", ({ response }) => response(200).json({})),
            http.get("/api/datatypes", ({ response }) => response(200).json([])),
            http.get("/api/genomes", ({ response }) => response(200).json([])),
        );
    });

    function openWizard(collectionType: SampleSheetCollectionType) {
        return mount(SampleSheetWizard as object, {
            localVue: getLocalVue(),
            pinia: createTestingPinia({
                createSpy: jest.fn,
                initialState: {
                    historyStore: {
                        storedCurrentHistoryId: "history-1",
                        storedHistories: { "history-1": { id: "history-1" } },
                    },
                },
            }),
            propsData: {
                collectionType,
                fileSourcesConfigured: false,
                extendedCollectionType: { columnDefinitions: [] },
            },
        });
    }

    /** Paste links into the form, and go on to the sheet. */
    async function pasteIntoSheet(collectionType: SampleSheetCollectionType, rows: string[][]) {
        const wrapper = openWizard(collectionType);
        await wrapper.find("[data-import-source-from='pasted_table']").trigger("click");
        await wrapper.find(".go-next-btn").trigger("click");
        await wrapper.find(".paste-data textarea").setValue(rows.map((row) => row.join("\t")).join("\n"));
        await wrapper.find(".go-next-btn").trigger("click");
        await flushPromises();
        return wrapper;
    }

    type Wrapper = ReturnType<typeof openWizard>;

    function sheetRows(wrapper: Wrapper): Record<string, unknown>[] {
        return wrapper.findComponent({ name: "AgGridVue" }).props("rowData");
    }

    function identifiers(wrapper: Wrapper) {
        return sheetRows(wrapper).map((row) => row["list_identifiers"]);
    }

    /** Go to the next step. On the sheet, this is the Import button. */
    async function clickNext(wrapper: Wrapper) {
        await wrapper.find(".go-next-btn").trigger("click");
        await flushPromises();
    }

    it("names samples after their files", async () => {
        const wrapper = await pasteIntoSheet("sample_sheet", [[`${BASE}/a.fastq.gz`], [`${BASE}/b.sf`]]);

        expect(identifiers(wrapper)).toEqual(["a", "b"]);
    });

    it("names automatic pairs, and files that are left over, after their files", async () => {
        const wrapper = await pasteIntoSheet("sample_sheet:paired_or_unpaired", [
            [`${BASE}/a_1.fq`],
            [`${BASE}/a_2.fq`],
            [`${BASE}/b.fq?download=1`],
        ]);
        await clickNext(wrapper); // past the step that shows the pairs

        expect(identifiers(wrapper)).toEqual(["a", "b"]);
    });

    it("finds pairs of files without an extension, also if their queries differ", async () => {
        const wrapper = await pasteIntoSheet("sample_sheet:paired", [[`${BASE}/a_1?key=x`], [`${BASE}/a_2?key=y`]]);

        expect(identifiers(wrapper)).toEqual(["a"]);
    });

    it("names the pairs of custom filters", async () => {
        const wrapper = await pasteIntoSheet("sample_sheet:paired", [[`${BASE}/a_fwd.fq`], [`${BASE}/a_rev.fq`]]);
        const filters = wrapper.findAll("[data-description='auto pairing'] input");
        await filters.at(0).setValue("_fwd");
        await filters.at(1).setValue("_rev");
        await clickNext(wrapper); // past the step that shows the pairs

        expect(identifiers(wrapper)).toEqual(["a"]);

        await wrapper.find(".go-back-btn").trigger("click");
        expect(wrapper.find("[data-description='auto pairing']").exists()).toBe(true);
    });

    it("replaces the rows with those of a sheet that is dropped on them", async () => {
        const row = { url: `${BASE}/2.sf`, list_identifiers: "dropped" };
        server.use(
            http.post("/api/sample_sheet_workbook/parse", ({ response }) =>
                response(200).json({ rows: [row], extra_columns: [], parse_log: [] }),
            ),
        );
        const wrapper = await pasteIntoSheet("sample_sheet", [[`${BASE}/1.sf`, "pasted"]]);
        const files = [new File(["any"], "sheet.xlsx")];
        const pastedRows = sheetRows(wrapper);

        await wrapper.find(".dropzone").trigger("drop", { dataTransfer: { files } });
        // Reading the file takes a few turns of the event loop.
        for (let turn = 0; turn < 100 && identifiers(wrapper)[0] === "pasted"; turn++) {
            await flushPromises();
        }
        expect(sheetRows(wrapper)).toEqual([row]);
        expect(sheetRows(wrapper)).not.toBe(pastedRows); // The grid doesn't notice changes inside of its array.
    });
});
