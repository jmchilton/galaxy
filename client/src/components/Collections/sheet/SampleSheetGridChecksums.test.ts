import { createTestingPinia } from "@pinia/testing";
import { shallowMount } from "@vue/test-utils";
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

describe("SampleSheetGrid checksums", () => {
    beforeEach(() => {
        server.use(
            http.get("/api/configuration", ({ response }) => response(200).json({})),
            http.get("/api/datatypes", ({ response }) => response(200).json([])),
            http.get("/api/genomes", ({ response }) => response(200).json([])),
        );
    });

    async function mountGrid(
        row: Record<string, string>,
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
});
