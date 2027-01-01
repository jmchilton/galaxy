import { createTestingPinia } from "@pinia/testing";
import { shallowMount } from "@vue/test-utils";
import type { ColDef } from "ag-grid-community";
import flushPromises from "flush-promises";
import { getLocalVue } from "tests/jest/helpers";

import { useServerMock } from "@/api/client/__mocks__";
import type { SampleSheetCollectionType } from "@/api/datasetCollections";
import type { HdcaUploadTarget, NestedElement, UrlDataElement } from "@/api/tools";
import type { ParsedFetchWorkbookColumn, ParsedSampleSheetWorkbook } from "@/components/Collections/wizard/types";

import SampleSheetGrid from "./SampleSheetGrid.vue";

jest.mock("ag-grid-vue", () => ({
    AgGridVue: { name: "AgGridVue", props: ["rowData", "columnDefs"], render: () => null },
}));

const { server, http } = useServerMock();

const PAIR = { url: "https://example.org/a_1.fq", url_1: "https://example.org/a_2.fq", list_identifiers: "a" };

describe("SampleSheetGrid metadata", () => {
    beforeEach(() => {
        server.use(
            http.get("/api/configuration", ({ response }) => response(200).json({})),
            http.get("/api/datatypes", ({ response }) => response(200).json([])),
            http.get("/api/genomes", ({ response }) => response(200).json([])),
        );
    });

    async function mountGrid(
        row: Record<string, string | number>,
        extraColumns: ParsedFetchWorkbookColumn[],
        collectionType: SampleSheetCollectionType,
    ) {
        const initialElements: ParsedSampleSheetWorkbook = { rows: [row], extra_columns: extraColumns, parse_log: [] };
        const wrapper = shallowMount(SampleSheetGrid as object, {
            localVue: getLocalVue(),
            pinia: createTestingPinia({ createSpy: jest.fn }),
            propsData: {
                currentHistoryId: "history-1",
                collectionType,
                columnDefinitions: [],
                initialElements,
                busy: false,
            },
        });
        await flushPromises();
        return wrapper;
    }

    type Wrapper = Awaited<ReturnType<typeof mountGrid>>;

    function requestedElement(wrapper: Wrapper) {
        (wrapper.vm as unknown as { attemptCreate: () => void }).attemptCreate();
        const [target] = wrapper.emitted("on-fetch-target")![0] as [HdcaUploadTarget];
        return target.elements[0]!;
    }

    it("sends the checksum of a file", async () => {
        const wrapper = await mountGrid(
            { url: "https://example.org/a.txt", list_identifiers: "a", hash_md5: "abc" },
            [{ title: "MD5", type: "hash_md5", type_index: 0 }],
            "sample_sheet",
        );

        expect((requestedElement(wrapper) as UrlDataElement).MD5).toBe("abc");
    });

    it("sends a lone checksum of a pair with the forward file", async () => {
        const wrapper = await mountGrid(
            { ...PAIR, hash_md5: "abc" },
            [{ title: "MD5", type: "hash_md5", type_index: 0 }],
            "sample_sheet:paired",
        );

        const [forward, reverse] = (requestedElement(wrapper) as NestedElement).elements as UrlDataElement[];
        expect(forward!.MD5).toBe("abc");
        expect(reverse!.MD5).toBeUndefined();
    });

    it("shows and sends the two checksums of a pair, each with its own file", async () => {
        const wrapper = await mountGrid(
            { ...PAIR, hash_md5: "abc", hash_md5_1: "def" },
            [
                { title: "MD5 1", type: "hash_md5", type_index: 0 },
                { title: "MD5 2", type: "hash_md5", type_index: 1 },
            ],
            "sample_sheet:paired",
        );

        const { rowData, columnDefs } = wrapper.findComponent({ name: "AgGridVue" }).props();
        const shownUnder = (title: string) =>
            rowData[0][(columnDefs as ColDef[]).find(({ headerName }) => headerName === title)!.field!];
        expect(shownUnder("MD5 1")).toBe("abc");
        expect(shownUnder("MD5 2")).toBe("def");

        const { elements } = requestedElement(wrapper) as NestedElement;
        expect(elements).toMatchObject([
            { name: "forward", MD5: "abc" },
            { name: "reverse", MD5: "def" },
        ]);
    });

    it("sends the tags of every tag column", async () => {
        const wrapper = await mountGrid(
            { url: "https://example.org/a.txt", list_identifiers: "a", tags: "treated, batch1", tags_1: "liver" },
            [
                { title: "Tags 1", type: "tags", type_index: 0 },
                { title: "Tags 2", type: "tags", type_index: 1 },
            ],
            "sample_sheet",
        );

        expect((requestedElement(wrapper) as UrlDataElement).tags).toEqual(["treated", "batch1", "liver"]);
    });

    it("reads a number in a tag column as a tag", async () => {
        const wrapper = await mountGrid(
            { url: "https://example.org/a.txt", list_identifiers: "a", tags: "liver", tags_1: 7 },
            [
                { title: "Tags 1", type: "tags", type_index: 0 },
                { title: "Tags 2", type: "tags", type_index: 1 },
            ],
            "sample_sheet",
        );

        expect((requestedElement(wrapper) as UrlDataElement).tags).toEqual(["liver", "7"]);
    });
});
