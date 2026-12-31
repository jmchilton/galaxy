import type { ColumnResizedEvent, GridApi, GridReadyEvent, GridSizeChangedEvent } from "ag-grid-community";
import { describe, expect, it, vi } from "vitest";

import { useAgGrid } from "./useAgGrid";

type Listener = (event: object) => void;

/** A grid that is ready and has been sized once; `sized` counts the fits since then. */
function setupReadyGrid({ refitOnWidthChange = true, forceGridSize = undefined as (() => void) | undefined } = {}) {
    const listeners = new Map<string, Listener>();
    const api = {
        sizeColumnsToFit: vi.fn(),
        addEventListener: (type: string, listener: Listener) => listeners.set(type, listener),
    };
    useAgGrid(forceGridSize, { refitOnWidthChange }).onGridReady({ api: api as unknown as GridApi } as GridReadyEvent);
    const sized = forceGridSize ? vi.mocked(forceGridSize) : api.sizeColumnsToFit;
    expect(sized).toHaveBeenCalledTimes(1);
    sized.mockClear();
    return {
        sized,
        gridWidthIs: (clientWidth: number, clientHeight = 500) =>
            listeners.get("gridSizeChanged")?.({ clientWidth, clientHeight } as GridSizeChangedEvent),
        columnResizedBy: (source: ColumnResizedEvent["source"]) =>
            listeners.get("columnResized")?.({ source } as ColumnResizedEvent),
    };
}

describe("useAgGrid", () => {
    it("fits the columns once, when the grid is ready, unless asked to refit", () => {
        const { sized, gridWidthIs } = setupReadyGrid({ refitOnWidthChange: false });
        gridWidthIs(700);
        expect(sized).not.toHaveBeenCalled();
    });

    describe("with refitOnWidthChange", () => {
        it("fits the columns again when the grid's width changes", () => {
            const { sized, gridWidthIs } = setupReadyGrid();
            gridWidthIs(400);
            gridWidthIs(700);
            expect(sized).toHaveBeenCalledTimes(2);
        });

        it("leaves the columns alone when only the grid's height changes", () => {
            const { sized, gridWidthIs } = setupReadyGrid();
            gridWidthIs(400, 500);
            gridWidthIs(400, 300);
            expect(sized).toHaveBeenCalledTimes(1);
        });

        it("doesn't fit the columns to a hidden grid", () => {
            const { sized, gridWidthIs } = setupReadyGrid();
            gridWidthIs(0);
            expect(sized).not.toHaveBeenCalled();
        });

        it("keeps a width the user dragged, since fitting would reset it", () => {
            const { sized, gridWidthIs, columnResizedBy } = setupReadyGrid();
            columnResizedBy("uiColumnResized");
            gridWidthIs(700);
            expect(sized).not.toHaveBeenCalled();
        });

        it("keeps refitting after the grid's own fit resizes the columns", () => {
            const { sized, gridWidthIs, columnResizedBy } = setupReadyGrid();
            columnResizedBy("sizeColumnsToFit");
            gridWidthIs(700);
            expect(sized).toHaveBeenCalledTimes(1);
        });

        it("sizes the grid with the caller's function when given one", () => {
            const { sized, gridWidthIs } = setupReadyGrid({ forceGridSize: vi.fn() });
            gridWidthIs(400);
            expect(sized).toHaveBeenCalledTimes(1);
        });
    });
});
