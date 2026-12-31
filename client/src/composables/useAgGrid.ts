import "ag-grid-community/styles/ag-grid.min.css";
import "ag-grid-community/styles/ag-theme-alpine.min.css";

import type { ColumnResizedEvent, GridApi, GridReadyEvent } from "ag-grid-community";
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
    /** Sizes the grid's columns. Defaults to fitting them to the grid's width. */
    forceGridSize?: () => void;
    /**
     * Size the grid again when its own size changes, as when a side panel opens or closes. Fitting resets
     * every column's width, so `resize` does nothing once the user has dragged a column to a width of their own.
     */
    refitOnResize?: boolean;
}

export function useAgGrid({ forceGridSize, refitOnResize = false }: UseAgGridOptions = {}) {
    const gridApi = ref<GridApi | null>(null);
    const theme = "ag-theme-alpine";

    const sizeColumns = forceGridSize ?? (() => gridApi.value?.sizeColumnsToFit());

    // Only `refitOnResize` tracks this, so without it `resize` always sizes the columns.
    let userSizedAColumn = false;

    function resize() {
        if (!userSizedAColumn) {
            sizeColumns();
        }
    }

    function resizeOnNextTick() {
        nextTick(resize);
    }

    function onColumnResized(event: ColumnResizedEvent) {
        // While a resize handle is dragged the grid sends an unfinished event for each change in width. Its
        // finished event follows even when nothing changed, as after a click on the handle.
        const dragged = event.source === "uiColumnResized" && !event.finished;
        if (dragged || event.source === "autosizeColumns") {
            userSizedAColumn = true;
        }
    }

    function onGridReady(params: GridReadyEvent) {
        gridApi.value = params.api;
        userSizedAColumn = false;
        resize();
        if (refitOnResize) {
            params.api.addEventListener("gridSizeChanged", resize);
            params.api.addEventListener("columnResized", onColumnResized);
        }
    }

    return { AgGridVue, gridApi, resize, resizeOnNextTick, onGridReady, theme };
}
