import "ag-grid-community/styles/ag-grid.min.css";
import "ag-grid-community/styles/ag-theme-alpine.min.css";

import type { ColDef, GridApi, GridReadyEvent } from "ag-grid-community";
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
 * A `minWidth` for columns that share the grid's width, so that a grid too narrow for its columns
 * scrolls sideways instead. Wide enough for an accession like SRR5680996 with the cell's padding.
 */
export const READABLE_COLUMN_MIN_WIDTH = 125;

/**
 * Column defaults for a grid whose columns share its width. AG Grid follows the grid's width when it changes,
 * as when a side panel opens or closes, and a column the user drags keeps the width they gave it.
 *
 * `initialFlex` rather than `flex`, which AG Grid would apply again, over a dragged width, each time the grid is
 * given new column definitions.
 */
export const FLEXED_COLUMN_DEFAULTS: ColDef = { initialFlex: 1, minWidth: READABLE_COLUMN_MIN_WIDTH };

/**
 * `sizeColumns` is for a grid that sizes its own columns instead of flexing them. It runs once the grid is ready,
 * and when the grid asks for it with `resizeOnNextTick`.
 */
export function useAgGrid(sizeColumns?: () => void) {
    const gridApi = ref<GridApi | null>(null);
    const theme = "ag-theme-alpine";

    function resizeOnNextTick() {
        if (sizeColumns) {
            nextTick(sizeColumns);
        }
    }

    function onGridReady(params: GridReadyEvent) {
        gridApi.value = params.api;
        sizeColumns?.();
    }

    return { AgGridVue, gridApi, resizeOnNextTick, onGridReady, theme };
}
