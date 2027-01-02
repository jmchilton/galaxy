import { useDebounceFn } from "@vueuse/core";
import { computed, ref, watch } from "vue";

import type { SampleSheetColumnDefinition } from "@/api";
import type { SampleSheetCollectionType } from "@/api/datasetCollections";
import { parseWorkbook, withAutoListIdentifiers } from "@/components/Collections/sheet/workbooks";
import { errorMessageAsString } from "@/utils/simple-error";

import { readSampleSheetTable } from "./sampleSheetTable";
import type { InitialElements, ParsedSampleSheetWorkbook } from "./types";

interface SampleSheet {
    collectionType: SampleSheetCollectionType;
    columnDefinitions: SampleSheetColumnDefinition[];
}

/**
 * Fills a sheet from the text of a pasted table or a dataset. The parser of uploaded workbooks reads it
 * if it holds more than links and names.
 */
export function useSampleSheetTable(source: () => string | undefined, sheet: () => SampleSheet) {
    // The definitions are often replaced by equal ones, which must not read the table again and reset the sheet.
    const collectionType = computed(() => sheet().collectionType);
    const ownColumnCount = computed(() => sheet().columnDefinitions.length);
    const table = computed(() => readSampleSheetTable(source() ?? "", collectionType.value, ownColumnCount.value));

    const workbook = ref<ParsedSampleSheetWorkbook>();
    const error = ref<string>();
    const isParsing = ref(false);
    let currentRequest = 0;

    const parse = useDebounceFn(async (request: number, encode: () => string) => {
        let result: Awaited<ReturnType<typeof parseWorkbook>> | undefined;
        let failure: unknown;
        try {
            result = await parseWorkbook(collectionType.value, sheet().columnDefinitions, "URI", encode());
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

    watch(table, (newTable) => {
        currentRequest++;
        workbook.value = undefined;
        error.value = undefined;
        isParsing.value = newTable?.kind === "sheet";
        if (newTable?.kind === "sheet") {
            parse(currentRequest, newTable.encode);
        }
    });

    /** What fills the sheet, undefined as long as the table isn't read or its links aren't paired. */
    const elements = computed<InitialElements | undefined>(() =>
        table.value?.kind === "rows" ? withAutoListIdentifiers(table.value.rows) : workbook.value,
    );
    const linksToPair = computed(() => (table.value?.kind === "files" ? table.value.links : undefined));
    const isRead = computed(() => Boolean(elements.value ?? linksToPair.value));

    return { elements, linksToPair, isRead, error, isParsing };
}
