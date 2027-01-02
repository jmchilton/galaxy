import { useDebounceFn } from "@vueuse/core";
import { computed, ref, watch } from "vue";

import type { SampleSheetColumnDefinitions } from "@/api";
import type { SampleSheetCollectionType } from "@/api/datasetCollections";
import { parseWorkbook } from "@/components/Collections/sheet/workbooks";
import { rawToTable } from "@/components/Collections/tables";
import { errorMessageAsString } from "@/utils/simple-error";

import { isCommaSeparatedTable, sampleSheetTableKind, tableToBase64Tsv, textToBase64 } from "./sampleSheetTable";
import type { ParsedSampleSheetWorkbook } from "./types";

interface SourceTable {
    rows: string[][];
    text: string;
}

interface SampleSheet {
    collectionType: SampleSheetCollectionType;
    columnDefinitions: SampleSheetColumnDefinitions;
}

/** Reads a pasted table or a dataset with the parser of uploaded workbooks, if it holds more than links and names. */
export function useSampleSheetTable(source: () => SourceTable | undefined, sheet: () => SampleSheet) {
    const table = computed(source);
    const isCommaSeparated = computed(() => {
        const { collectionType, columnDefinitions } = sheet();
        return isCommaSeparatedTable(table.value?.text ?? "", collectionType, columnDefinitions);
    });
    const tableKind = computed(() => {
        if (isCommaSeparated.value) {
            return "sheet";
        }
        return table.value && sampleSheetTableKind(table.value.rows, sheet().collectionType);
    });
    const isSheetTable = computed(() => tableKind.value === "sheet");
    const workbook = ref<ParsedSampleSheetWorkbook>();
    const error = ref<string>();
    const isParsing = ref(false);
    let currentRequest = 0;

    const parse = useDebounceFn(async (request: number, text: string) => {
        const { collectionType, columnDefinitions } = sheet();
        let result: Awaited<ReturnType<typeof parseWorkbook>> | undefined;
        let failure: unknown;
        try {
            // Blank lines are kept so the row numbers in an error match the text.
            const content = isCommaSeparated.value
                ? textToBase64(text)
                : tableToBase64Tsv(rawToTable(text, { keepBlankLines: true }));
            result = await parseWorkbook(collectionType, columnDefinitions, "URI", content);
        } catch (e) {
            failure = e;
        }
        if (request !== currentRequest) {
            return;
        }
        isParsing.value = false;
        if (!result?.data) {
            error.value = errorMessageAsString(failure ?? result?.error);
        } else if (result.data.rows.length === 0) {
            error.value = "The table has a header row but no rows of data.";
        } else {
            workbook.value = result.data;
        }
    }, 300);

    watch(table, () => {
        currentRequest++;
        workbook.value = undefined;
        error.value = undefined;
        isParsing.value = isSheetTable.value;
        if (table.value && isSheetTable.value) {
            parse(currentRequest, table.value.text);
        }
    });

    return { tableKind, isSheetTable, workbook, error, isParsing };
}
