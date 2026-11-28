import { describe, expect, it, vi } from "vitest";
import { createMemoryHistory, createRouter, type RouteLocationNormalizedLoaded } from "vue-router";

import AdminRoutes from "./admin-routes";

vi.mock("@/app", () => ({
    getGalaxyInstance: () => ({
        config: {
            registration_warning_message: "warning",
            mailing_join_addr: "join@example.org",
            server_mail_configured: true,
        },
        session_csrf_token: "token",
    }),
}));

function resolveProps(route: RouteLocationNormalizedLoaded) {
    const props = route.matched.at(-1)?.props.default;
    return typeof props === "function" ? props(route) : props;
}

async function routeTo(path: string) {
    const router = createRouter({ history: createMemoryHistory(), routes: AdminRoutes });
    await router.push(path);
    return router.currentRoute.value;
}

describe("admin routes", () => {
    it("marks admin children as requiring admin", async () => {
        const route = await routeTo("/admin/jobs");
        expect(route.meta.requiresAdmin).toBe(true);
    });

    it("passes the query message to admin grids", async () => {
        const route = await routeTo("/admin/users?message=Saved");
        expect(resolveProps(route)).toMatchObject({ gridMessage: "Saved" });
    });

    it("passes the query id to admin forms", async () => {
        expect(resolveProps(await routeTo("/admin/form/edit_quota?id=Q1"))).toEqual({ quotaId: "Q1" });
        expect(resolveProps(await routeTo("/admin/form/edit_form?id=F1"))).toEqual({
            url: "/forms/edit_form?id=F1",
            redirect: "/admin/forms",
        });
    });

    it("passes the registration config to the user create form", async () => {
        expect(resolveProps(await routeTo("/admin/users/create"))).toEqual({
            redirect: "/admin/users",
            registrationWarningMessage: "warning",
            mailingJoinAddr: "join@example.org",
            serverMailConfigured: true,
            sessionCsrfToken: "token",
        });
    });

    it("passes the tool security query to its pages, which require admin", async () => {
        const guid = "toolshed.example.org/repos/owner/repo/tool/1.0";
        const detail = await routeTo(`/admin/tool_security/tool?tool_id=${encodeURIComponent(guid)}&tool_version=1.0`);
        expect(detail.meta.requiresAdmin).toBe(true);
        expect(resolveProps(detail)).toEqual({ toolId: guid, toolVersion: "1.0" });
        expect(resolveProps(await routeTo("/admin/tool_security/tool?tool_id=cat1"))).toEqual({
            toolId: "cat1",
            toolVersion: null,
        });
        const list = await routeTo("/admin/tool_security");
        expect(list.meta.requiresAdmin).toBe(true);
        expect(list.matched.at(-1)?.path).toBe("/admin/tool_security");
        const patches = await routeTo("/admin/tool_patches?collection=c&path=patches%2F_local%2Fcat1%2F1.0.yml");
        expect(patches.meta.requiresAdmin).toBe(true);
        expect(resolveProps(patches)).toEqual({ collection: "c", path: "patches/_local/cat1/1.0.yml" });
        expect(resolveProps(await routeTo("/admin/tool_patches"))).toEqual({ collection: null, path: null });
    });

    it("routes data manager jobs by name with the id as a prop", async () => {
        const route = await routeTo("/admin/data_manager/jobs/D1");
        expect(route.name).toEqual("DataManagerJobs");
        expect(route.matched.at(-1)?.props.default).toBe(true);
    });
});
