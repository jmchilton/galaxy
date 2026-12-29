import "ag-grid-community/styles/ag-grid.min.css";
import "ag-grid-community/styles/ag-theme-alpine.min.css";

import type { ColumnApi, GridApi, GridReadyEvent } from "ag-grid-community";
import { defineAsyncComponent, nextTick, ref } from "vue";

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
