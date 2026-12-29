import "ag-grid-community/styles/ag-grid.min.css";
import "ag-grid-community/styles/ag-theme-alpine.min.css";

import type { ColumnApi, GridApi, GridReadyEvent } from "ag-grid-community";
import { defineAsyncComponent, nextTick, ref } from "vue";

/**
 * A `minWidth` for columns that are fitted to the grid's width, so that a grid too narrow for its columns
 * scrolls sideways instead. Wide enough for an accession like SRR5680996 with the cell's padding.
 */
export const READABLE_COLUMN_MIN_WIDTH = 125;

/** `forceGridSize` defaults to fitting the columns to the grid's width. */
export function useAgGrid(forceGridSize?: () => void) {
    const gridApi = ref<GridApi | null>(null);
    const columnApi = ref<ColumnApi | null>(null);
    const theme = "ag-theme-alpine";

    const resize = forceGridSize ?? (() => gridApi.value?.sizeColumnsToFit());

    function resizeOnNextTick() {
        nextTick(resize);
    }

    function onGridReady(params: GridReadyEvent) {
        gridApi.value = params.api;
        columnApi.value = params.columnApi;
        resize();
    }

    const AgGridVue = defineAsyncComponent(async () => {
        const { AgGridVue } = await import("ag-grid-vue");
        return AgGridVue;
    });

    return { AgGridVue, gridApi, columnApi, resize, resizeOnNextTick, onGridReady, theme };
}
