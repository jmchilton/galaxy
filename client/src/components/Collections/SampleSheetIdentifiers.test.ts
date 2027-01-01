import { createTestingPinia } from "@pinia/testing";
import { mount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { getLocalVue } from "tests/jest/helpers";

import { HttpResponse, useServerMock } from "@/api/client/__mocks__";
import type { SampleSheetCollectionType } from "@/api/datasetCollections";
import { Toast } from "@/composables/toast";

import SampleSheetWizard from "./SampleSheetWizard.vue";

jest.mock("ag-grid-vue", () => ({
    AgGridVue: { name: "AgGridVue", props: ["rowData", "columnDefs"], render: () => null },
}));

const { server, http } = useServerMock();

const BASE = "https://example.org";

describe("SampleSheetWizard identifiers", () => {
    const onImport = jest.fn();

    beforeEach(() => {
        server.use(
            http.get("/api/configuration", ({ response }) => response(200).json({})),
            http.get("/api/datatypes", ({ response }) => response(200).json([])),
            http.get("/api/genomes", ({ response }) => response(200).json([])),
            http.post("/api/tools/fetch", ({ response }) => {
                onImport();
                return response.untyped(HttpResponse.json({ jobs: [{ id: "job-1" }] }));
            }),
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

    it.each([
        ["with two extensions", ["s1/reads.fq.gz", "s2/reads.fq.gz"], ["reads", "reads_2"]],
        ["that differ in their extension", ["reads.fq", "reads.bam"], ["reads", "reads_2"]],
        [
            "when a later file has the numbered name",
            ["s1/quant.sf", "s2/quant.sf", "s3/quant_2.sf"],
            ["quant", "quant_3", "quant_2"],
        ],
        [
            "whose links have a query",
            ["reads.fq.gz?download=1", "get?id=1", "get?id=2"],
            ["reads", "get?id=1", "get?id=2"],
        ],
        ["whose name is only an extension", ["s1/.fastq.gz", "s2/.fastq.gz"], [".fastq.gz", ".fastq.gz_2"]],
    ])("numbers the identifiers of files %s", async (_, files, expected) => {
        const wrapper = await pasteIntoSheet(
            "sample_sheet",
            files.map((file) => [`${BASE}/${file}`]),
        );

        expect(identifiers(wrapper)).toEqual(expected);
    });

    it("keeps given names, and doesn't give them to other files", async () => {
        const wrapper = await pasteIntoSheet("sample_sheet", [
            [`${BASE}/s1/quant.sf`, ""],
            [`${BASE}/s2/reads.sf`, "quant"],
        ]);

        expect(identifiers(wrapper)).toEqual(["quant_2", "quant"]);
    });

    it("keeps the columns after the identifiers for the spreadsheet to download", async () => {
        let downloadedRows: unknown;
        server.use(
            http.post("/api/sample_sheet_workbook", async ({ request, response }) => {
                downloadedRows = (await request.json()).prefix_values;
                return response.untyped(HttpResponse.json({}, { status: 500 }));
            }),
        );
        jest.spyOn(console, "error").mockImplementationOnce(() => {}); // for the download that fails
        const wrapper = await pasteIntoSheet("sample_sheet", [
            [`${BASE}/1.sf`, "", "treated"],
            [`${BASE}/2.sf`, "given", "control"],
        ]);

        await wrapper.find(".below-grid-link a").trigger("click");
        await flushPromises();

        expect(downloadedRows).toEqual([
            [`${BASE}/1.sf`, "1", "treated"],
            [`${BASE}/2.sf`, "given", "control"],
        ]);
    });

    it("numbers automatic pairs and left over files with the same names", async () => {
        const files = ["s1/reads_1.fq", "s1/reads_2.fq", "s2/reads_1.fq", "s2/reads_2.fq", "s3/reads.fq"];
        const wrapper = await pasteIntoSheet(
            "sample_sheet:paired_or_unpaired",
            files.map((file) => [`${BASE}/${file}`]),
        );
        await clickNext(wrapper); // past the step that shows the pairs

        expect(identifiers(wrapper)).toEqual(["reads", "reads_2", "reads_3"]);
    });

    it.each([
        ["in the path", "s1/reads_1.fq?key=/x", "s2/reads_1.fq?key=/y", "s2/reads_2.fq?key=/z", "s1/reads_2.fq?key=/w"],
        [
            "in the query",
            "get?f=/s1/reads_1.fq",
            "get?f=/s2/reads_1.fq",
            "get?f=/s2/reads_2.fq",
            "get?f=/s1/reads_2.fq",
        ],
    ])("pairs files of the same folder %s of their links", async (_, ...files) => {
        const [first, second, secondReverse, firstReverse] = files.map((file) => `${BASE}/${file}`);
        const wrapper = await pasteIntoSheet("sample_sheet:paired", [
            [first!],
            [second!],
            [secondReverse!],
            [firstReverse!],
        ]);

        expect(sheetRows(wrapper).map((row) => [row["url"], row["url_1"]])).toEqual([
            [first, firstReverse],
            [second, secondReverse],
        ]);
    });

    it("shows the pairs before the sheet if files of different samples are left over", async () => {
        const files = ["s2_1.fq", "s2_2.fq", "s11_1.fq", "s1_2.fq"];
        const wrapper = await pasteIntoSheet(
            "sample_sheet:paired",
            files.map((file) => [`${BASE}/${file}`]),
        );

        expect(wrapper.find("[data-description='auto pairing']").exists()).toBe(true);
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

    it("names pairs that are pasted in two columns after both files", async () => {
        const wrapper = await pasteIntoSheet(
            "sample_sheet:paired_or_unpaired",
            [
                ["a_1.fq", "a_2.fq"],
                ["a_12_1.fq", "a_12_2.fq"],
                ["b_R1.fastq.gz", "b_R2.fastq.gz"],
                ["s1/reads_forward.fq?x=1", "s1/reads_reverse.fq?x=1"],
                ["s2/reads_forward.fq", "s2/reads_reverse.fq"],
                ["c_R1_L001.fq", "c_R2_L001.fq"],
                ["SRR100.fq", "SRR200.fq"],
                ["single.fq", ""],
            ].map((row) => row.map((file) => file && `${BASE}/${file}`)),
        );

        expect(identifiers(wrapper)).toEqual(["a", "a_12", "b", "reads", "reads_2", "c_L001", "SRR100", "single"]);
    });

    it.each([
        ["in the last column", []],
        ["before other columns", ["treated"]],
    ])("keeps the names of pairs that are given %s", async (_, otherColumns) => {
        const wrapper = await pasteIntoSheet("sample_sheet:paired", [
            [`${BASE}/a_1.fq`, `${BASE}/a_2.fq`, "control", ...otherColumns],
            [`${BASE}/b_1.fq`, `${BASE}/b_2.fq`, "", ...otherColumns],
        ]);

        expect(identifiers(wrapper)).toEqual(["control", "b"]);
        expect(sheetRows(wrapper)[0]).toMatchObject({ url: `${BASE}/a_1.fq`, url_1: `${BASE}/a_2.fq` });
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

    it("imports nothing until each sample has its own identifier", async () => {
        const showError = jest.spyOn(Toast, "error");
        const wrapper = await pasteIntoSheet("sample_sheet", [
            [`${BASE}/1.sf`, "a"],
            [`${BASE}/2.sf`, "a"],
            [`${BASE}/3.sf`, "a"],
            [`${BASE}/4.sf`, "b"],
            [`${BASE}/5.sf`, "b"],
        ]);
        const rows = sheetRows(wrapper);

        rows[3]!["list_identifiers"] = " ";
        await clickNext(wrapper);
        expect(showError).toHaveBeenLastCalledWith(`"Element identifier" is missing for ${BASE}/4.sf.`);

        rows[3]!["list_identifiers"] = "b";
        await clickNext(wrapper);
        expect(showError).toHaveBeenLastCalledWith(
            `"Element identifier" must be unique, but "a" is used for ${BASE}/1.sf, ${BASE}/2.sf and 1 more. Also repeated: "b".`,
        );
        expect(onImport).not.toHaveBeenCalled();

        rows.forEach((row, index) => (row["list_identifiers"] = `sample ${index}`));
        await clickNext(wrapper);
        expect(onImport).toHaveBeenCalledTimes(1);
        expect(showError).toHaveBeenCalledTimes(2);
    });
});
