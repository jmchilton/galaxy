import "ag-grid-community/styles/ag-grid.min.css";
import "ag-grid-community/styles/ag-theme-alpine.min.css";

import type { ColumnResizedEvent, GridApi, GridReadyEvent, GridSizeChangedEvent } from "ag-grid-community";
import { defineAsyncComponent, nextTick, ref } from "vue";

// ag-grid-vue3 is a Vue 3 component; under the app's MODE 2 compat its `v-model` would be rewritten to
// `value`/`input`. Compat checks each vnode's own component, so both the async wrapper and the grid opt out.
const VUE3_MODE = { compatConfig: { MODE: 3 as const } };
const AgGridVue = Object.assign(
    defineAsyncComponent(async () => {
        const { AgGridVue } = await import("ag-grid-vue3");
        return { ...AgGridVue, ...VUE3_MODE } as typeof AgGridVue;
    }),
    VUE3_MODE,
);

/**
 * A `minWidth` for columns that are fitted to the grid's width, so that a grid too narrow for its columns
 * scrolls sideways instead. Wide enough for an accession like SRR5680996 with the cell's padding.
 */
export const READABLE_COLUMN_MIN_WIDTH = 125;

interface UseAgGridOptions {
    /**
     * Size the grid again when its width changes, as when a side panel opens or closes. Fitting resets
     * every column's width, so this stops once the user has dragged a column to a width of their own.
     */
    refitOnWidthChange?: boolean;
}

/** `forceGridSize` defaults to fitting the columns to the grid's width. */
export function useAgGrid(forceGridSize?: () => void, { refitOnWidthChange = false }: UseAgGridOptions = {}) {
    const gridApi = ref<GridApi | null>(null);
    const theme = "ag-theme-alpine";

    const resize = forceGridSize ?? (() => gridApi.value?.sizeColumnsToFit());

    function resizeOnNextTick() {
        nextTick(resize);
    }

    function onGridReady(params: GridReadyEvent) {
        gridApi.value = params.api;
        resize();
        if (refitOnWidthChange) {
            params.api.addEventListener("gridSizeChanged", onGridSizeChanged);
            params.api.addEventListener("columnResized", onColumnResized);
        }
    }

    let fittedWidth = 0;
    let userSizedAColumn = false;

    function onGridSizeChanged(event: GridSizeChangedEvent) {
        // a hidden grid has no width, and a change in height alone leaves the columns as they are
        if (!userSizedAColumn && event.clientWidth > 0 && event.clientWidth !== fittedWidth) {
            fittedWidth = event.clientWidth;
            resize();
        }
    }

    function onColumnResized(event: ColumnResizedEvent) {
        if (event.source === "uiColumnResized") {
            userSizedAColumn = true;
        }
    }

    return { AgGridVue, gridApi, resize, resizeOnNextTick, onGridReady, theme };
}
