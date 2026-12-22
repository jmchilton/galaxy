import flushPromises from "flush-promises";
import { http as mswHttp } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type EffectScope, effectScope, type Ref, ref } from "vue";

import { HttpResponse, useServerMock } from "@/api/client/__mocks__";

import { usePdfViewer } from "./usePdfViewer";

const isTouchDevice = ref(true);

vi.mock("@/composables/useCompactViewport", () => ({
    useTouchDevice: () => ({ isTouchDevice }),
}));

const { server } = useServerMock();

const PDF_PLUGIN = { name: "pdf", description: "", href: "", html: "" };

let pluginRequests: string[];

/** Answers the plugin lookup of the composable as the server does, where the plugin is or is not installed. */
function servePlugin(installed: boolean) {
    server.use(
        mswHttp.get("/api/plugins/:id", ({ params }) => {
            pluginRequests.push(params.id as string);
            return installed
                ? HttpResponse.json(PDF_PLUGIN)
                : HttpResponse.json({ err_msg: "Not found", err_code: 404001 }, { status: 404 });
        }),
    );
}

let scope: EffectScope;

/** Runs the composable in a scope that ends with the test, as a component would. */
function setup(isPdf: Ref<boolean>) {
    return scope.run(() => usePdfViewer(isPdf))!;
}

describe("usePdfViewer", () => {
    beforeEach(() => {
        scope = effectScope();
        isTouchDevice.value = true;
        pluginRequests = [];
        servePlugin(true);
    });

    afterEach(() => scope.stop());

    it("leaves a PDF to the browser where a mouse is the main input", async () => {
        isTouchDevice.value = false;
        const { pdfViewer, pdfViewerPending } = setup(ref(true));
        await flushPromises();
        expect(pdfViewer.value).toBeNull();
        expect(pdfViewerPending.value).toBe(false);
        expect(pluginRequests).toEqual([]);
    });

    it("leaves other datasets alone on a touch device", async () => {
        const { pdfViewer, pdfViewerPending } = setup(ref(false));
        await flushPromises();
        expect(pdfViewer.value).toBeNull();
        expect(pdfViewerPending.value).toBe(false);
        expect(pluginRequests).toEqual([]);
    });

    it("shows a PDF with the PDF viewer on a touch device", async () => {
        const { pdfViewer, pdfViewerPending } = setup(ref(true));
        expect(pdfViewer.value).toBeNull();
        expect(pdfViewerPending.value).toBe(true);
        await flushPromises();
        expect(pluginRequests).toEqual(["pdf"]);
        expect(pdfViewer.value).toBe("pdf");
        expect(pdfViewerPending.value).toBe(false);
    });

    it("falls back to the browser where the PDF viewer is not installed", async () => {
        servePlugin(false);
        const { pdfViewer, pdfViewerPending } = setup(ref(true));
        await flushPromises();
        expect(pdfViewer.value).toBeNull();
        expect(pdfViewerPending.value).toBe(false);
    });

    it("looks for the PDF viewer once a PDF is on display", async () => {
        const isPdf = ref(false);
        const { pdfViewer } = setup(isPdf);
        isPdf.value = true;
        await flushPromises();
        expect(pdfViewer.value).toBe("pdf");
    });
});
