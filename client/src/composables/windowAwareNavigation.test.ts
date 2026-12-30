import { createLocalVue } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import VueRouter from "vue-router";

import { getGalaxyInstance } from "@/app";
import { Toast } from "@/composables/toast";

import { pushIgnoringNavCancel, pushUnlessMovedOn, trackLocation } from "./windowAwareNavigation";

vi.mock("@/app");
vi.mock("@/composables/toast", () => ({
    Toast: { error: vi.fn(), success: vi.fn() },
}));

const mockGetGalaxyInstance = vi.mocked(getGalaxyInstance);
const mockToastError = vi.mocked(Toast.error);

/** Stands in for the monkeypatched router (entry/analysis/router-push.js). */
function fakeRouter(push: (...args: unknown[]) => unknown) {
    return { push: vi.fn(push) } as never;
}

describe("pushIgnoringNavCancel", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        mockGetGalaxyInstance.mockReturnValue({ frame: { active: false } } as never);
    });

    it("tolerates a push that returns nothing", () => {
        // The monkeypatch returns undefined -- no promise to attach to -- when the window
        // manager takes the navigation, or when a confirmation is declined.
        const router = fakeRouter(() => undefined);

        expect(() => pushIgnoringNavCancel(router, "/pages/list")).not.toThrow();
    });

    it("swallows a cancelled navigation", async () => {
        const aborted = Object.assign(new Error("Navigation aborted"), { _isRouter: true, type: 4 });
        const router = fakeRouter(() => Promise.reject(aborted));

        pushIgnoringNavCancel(router, "/pages/list");
        await new Promise(process.nextTick);

        expect(mockToastError).not.toHaveBeenCalled();
    });

    it("reports a navigation that failed for any other reason", async () => {
        const router = fakeRouter(() => Promise.reject(new Error("boom")));

        pushIgnoringNavCancel(router, "/pages/list");
        await new Promise(process.nextTick);

        expect(mockToastError).toHaveBeenCalledWith("boom", "Navigation failed");
    });
});

describe("pushUnlessMovedOn", () => {
    createLocalVue().use(VueRouter);
    let router: VueRouter;

    beforeEach(async () => {
        vi.clearAllMocks();
        router = new VueRouter({ mode: "abstract", routes: [{ path: "*" }] });
        await router.push("/start?tab=1");
    });

    it("opens the page while the user is still where they asked for it", () => {
        const stillHere = trackLocation(router);

        pushUnlessMovedOn(router, "/pages/editor?id=1", stillHere, "Your new Report");

        expect(router.currentRoute.fullPath).toBe("/pages/editor?id=1");
        expect(Toast.success).not.toHaveBeenCalled();
    });

    it("offers a link once they have moved on", async () => {
        const stillHere = trackLocation(router);
        await router.push("/start?tab=2");

        pushUnlessMovedOn(router, "/pages/editor?id=1", stillHere, "Your new Report");

        expect(router.currentRoute.fullPath).toBe("/start?tab=2");
        expect(Toast.success).toHaveBeenCalledWith(
            expect.any(String),
            "Your new Report is ready",
            "/pages/editor?id=1",
        );
    });
});
