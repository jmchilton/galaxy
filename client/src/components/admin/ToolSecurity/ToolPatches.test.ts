import { getLocalVue } from "@tests/vitest/helpers";
import { mount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { describe, expect, it } from "vitest";

import { useServerMock } from "@/api/client/__mocks__";
import type { ToolAssessment, ToolPatchFileView, ToolSecurityOverview } from "@/api/toolSecurity";

import {
    appliedWithAdvisory,
    assessment,
    exposedState,
    FAILED_CHECKS,
    overviewFor,
    PATCH_FILE,
    patchState,
    UNREADABLE_CHECKS,
} from "./testData";

import ToolPatches from "./ToolPatches.vue";

const { server, http } = useServerMock();

const TOOLS = [
    assessment({ tool_id: "cleaned", patches: [patchState("applied")] }),
    assessment({ tool_id: "mismatched", patches: [patchState("mismatch", "patches/_local/mismatched/1.0.yml")] }),
    assessment({ tool_id: "partly_fixed", patches: [appliedWithAdvisory()] }),
];

async function mountPatches(
    overview: ToolSecurityOverview,
    props: Record<string, string> = {},
    patchFile: ToolPatchFileView = PATCH_FILE,
    tools: ToolAssessment[] = TOOLS,
) {
    const queries: Record<string, string>[] = [];
    const files: Record<string, string>[] = [];
    server.use(
        http.get("/api/admin/tool_security", ({ response }) => response(200).json(overview)),
        http.get("/api/admin/tool_security/tools", ({ request, response }) => {
            queries.push(Object.fromEntries(new URL(request.url).searchParams));
            return response(200).json(tools);
        }),
        http.get("/api/admin/tool_patches/file", ({ request, response }) => {
            files.push(Object.fromEntries(new URL(request.url).searchParams));
            return response(200).json(patchFile);
        }),
    );
    const wrapper = mount(ToolPatches as object, { global: getLocalVue(), props });
    await flushPromises();
    return { wrapper, queries, files };
}

describe("ToolPatches", () => {
    it("says when no collection is configured", async () => {
        const { wrapper, queries } = await mountPatches(overviewFor("off", false));
        expect(wrapper.find('[data-description="tool-patches-none"]').text()).toContain("tool_patch_paths");
        expect(queries).toEqual([]);
    });

    it("shows the collections, the policy and the patched tools, mismatches first", async () => {
        const { wrapper, queries } = await mountPatches(overviewFor("off"));
        expect(queries).toEqual([{ patched: "any" }]);
        const collections = wrapper.find("#g-table-tool-patches-collections").text();
        expect(collections).toContain("test-patches");
        expect(collections).toContain("abcdef012345");
        expect(collections).not.toContain("abcdef0123456789");
        const policy = wrapper.find('[data-description="tool-patches-policy"]').text();
        expect(policy).toContain("ordinary_inputs");
        expect(policy).toContain("dependency changes not allowed");
        const states = wrapper
            .findAll('#g-table-tool-patches-tools [data-badge-type="patch"]')
            .map((w) => w.attributes("data-badge-value"));
        expect(states).toEqual(["mismatch", "applied", "applied"]);
    });

    it("shows the advisory an applied patch leaves open", async () => {
        const { wrapper } = await mountPatches(overviewFor("off"));
        const rows = wrapper.findAll("#g-table-tool-patches-tools tbody tr");
        const partly = rows.find((row) => row.text().includes("partly_fixed"))!;
        expect(partly.find('[data-badge-type="patch"]').attributes("data-badge-value")).toBe("applied");
        expect(partly.text()).toContain("partial_fix: The patch fixes part of the hole. Upgrade to 1.1 or later.");
        const cleaned = rows.find((row) => row.text().includes("cleaned"))!;
        expect(cleaned.text()).not.toContain("partial_fix");
    });

    it("shows exposed tools first with the reasons of the failing checks, and checks that pass", async () => {
        const tools = [
            assessment({ tool_id: "mismatched", patches: [patchState("mismatch")] }),
            assessment({
                tool_id: "exposed_tool",
                patches: [
                    { ...patchState("applied"), checks: "failed", failed_checks: [...FAILED_CHECKS] },
                    exposedState(),
                ],
            }),
            assessment({ tool_id: "cleaned", patches: [{ ...patchState("applied"), checks: "passed" }] }),
            assessment({ tool_id: "fixed_otherwise", patches: [{ ...patchState("mismatch"), checks: "passed" }] }),
        ];
        const { wrapper } = await mountPatches(overviewFor("off"), {}, PATCH_FILE, tools);
        const rows = wrapper.findAll("#g-table-tool-patches-tools tbody tr");
        expect(rows.map((row) => row.find('[data-badge-type="patch"]').attributes("data-badge-value"))).toEqual([
            "exposed",
            "mismatch",
            "mismatch",
            "applied",
            "applied",
        ]);
        expect(rows[0]!.text()).toContain("exposed_tool");
        expect(rows[0]!.findAll('[data-description="tool-patches-failed-check"]').map((w) => w.text())).toEqual(
            FAILED_CHECKS,
        );
        const passing = rows.filter((row) => row.find('[data-description="tool-patches-checks-passed"]').exists());
        expect(passing.map((row) => row.find('[data-description="tool-patches-checks-passed"]').text())).toEqual([
            "fixed some other way (checks pass)",
            "passed",
        ]);
        expect(passing[0]!.text()).toContain("fixed_otherwise 1.0");
        expect(passing[1]!.text()).toContain("cleaned 1.0");
        await wrapper.find('[data-filter="state"]').setValue("exposed");
        expect(wrapper.findAll("#g-table-tool-patches-tools tbody tr")).toHaveLength(1);
    });

    it("shows checks this Galaxy can't read as unreadable, with their labels, also beside failing checks", async () => {
        const tools = [
            assessment({
                tool_id: "later_checks",
                patches: [
                    { ...patchState("applied"), checks: "unreadable", unreadable_checks: [...UNREADABLE_CHECKS] },
                ],
            }),
            assessment({
                tool_id: "exposed_tool",
                patches: [{ ...exposedState(), unreadable_checks: [UNREADABLE_CHECKS[1]!] }],
            }),
        ];
        const { wrapper } = await mountPatches(overviewFor("off"), {}, PATCH_FILE, tools);
        const rows = wrapper.findAll("#g-table-tool-patches-tools tbody tr");
        const later = rows.find((row) => row.text().includes("later_checks"))!;
        expect(later.find('[data-description="tool-patches-checks-unreadable"]').text()).toBe("checks unreadable");
        expect(later.find('[data-description="tool-patches-checks-passed"]').exists()).toBe(false);
        expect(later.findAll('[data-description="tool-patches-failed-check"]')).toHaveLength(0);
        expect(later.findAll('[data-description="tool-patches-unreadable-check"]').map((w) => w.text())).toEqual(
            UNREADABLE_CHECKS.map((label) => `not run: ${label}`),
        );
        const exposed = rows.find((row) => row.text().includes("exposed_tool"))!;
        expect(exposed.findAll('[data-description="tool-patches-failed-check"]').map((w) => w.text())).toEqual(
            FAILED_CHECKS,
        );
        expect(exposed.find('[data-description="tool-patches-checks-unreadable"]').exists()).toBe(false);
        expect(exposed.findAll('[data-description="tool-patches-unreadable-check"]').map((w) => w.text())).toEqual([
            "not run: check 2",
        ]);
    });

    it("lists each failing check's reason, also when two checks share one", async () => {
        const reason = FAILED_CHECKS[0]!;
        const tools = [
            assessment({ tool_id: "exposed_tool", patches: [{ ...exposedState(), failed_checks: [reason, reason] }] }),
        ];
        const { wrapper } = await mountPatches(overviewFor("off"), {}, PATCH_FILE, tools);
        const reasons = wrapper.findAll('[data-description="tool-patches-failed-check"]').map((w) => w.text());
        expect(reasons).toEqual([reason, reason]);
    });

    it("filters the patched tools by state", async () => {
        const { wrapper } = await mountPatches(overviewFor("off"));
        await wrapper.find('[data-filter="state"]').setValue("applied");
        expect(wrapper.findAll("#g-table-tool-patches-tools tbody tr")).toHaveLength(2);
        expect(wrapper.find("#g-table-tool-patches-tools").text()).toContain("cleaned");
    });

    it("opens a patch file with its ops, and its text on request", async () => {
        const { wrapper, files } = await mountPatches(overviewFor("off"));
        await wrapper.findAll('[data-description="tool-patches-open-file"]')[1]!.trigger("click");
        await flushPromises();
        expect(files).toEqual([{ collection: "test-patches", path: "patches/_local/cleaned/1.0.yml" }]);
        const view = wrapper.find('[data-description="tool-patches-file"]');
        expect(view.text()).toContain("Matched by cleaned 1.0");
        expect(view.find('[data-description="tool-patches-op"]').text()).toContain("+ echo '$clean_x'");
        expect(view.find('[data-description="tool-patches-raw"]').exists()).toBe(false);
        await view.find('[data-description="tool-patches-raw-toggle"]').trigger("click");
        expect(wrapper.find('[data-description="tool-patches-raw"]').text()).toContain("kind: security");
    });

    it("shows a file with no upstream entry and no fixed version", async () => {
        const reviewFinding: ToolPatchFileView = {
            ...PATCH_FILE,
            upstream: [],
            advisory: { fixed_in: "none", vulnerable: true, action: "info", code: "review_finding", reason: "r" },
        };
        const route = { collection: "test-patches", path: "patches/_local/cleaned/1.0.yml" };
        const { wrapper } = await mountPatches(overviewFor("off"), route, reviewFinding);
        const view = wrapper.find('[data-description="tool-patches-file"]');
        expect(view.text()).toContain("Kind security, reproducibility unusual_inputs. Matched by cleaned 1.0");
        expect(view.text()).toContain("Advisory review_finding: r (no fixed version known, info)");
        expect(view.find("a[href*='/pull/']").exists()).toBe(false);
    });

    it("names what this Galaxy ignores in a file", async () => {
        const route = { collection: "test-patches", path: "patches/_local/cleaned/1.0.yml" };
        const withIgnored: ToolPatchFileView = { ...PATCH_FILE, ignored: ["notes", "advisory.note"] };
        const { wrapper } = await mountPatches(overviewFor("off"), route, withIgnored);
        expect(wrapper.find('[data-description="tool-patches-ignored"]').text()).toBe(
            "This Galaxy ignores in this file: notes, advisory.note.",
        );
        const { wrapper: plain } = await mountPatches(overviewFor("off"), route);
        expect(plain.find('[data-description="tool-patches-ignored"]').exists()).toBe(false);
    });

    it("leaves the no fixed version note off other files", async () => {
        const { wrapper } = await mountPatches(overviewFor("off"), {
            collection: "test-patches",
            path: "patches/_local/cleaned/1.0.yml",
        });
        const text = wrapper.find('[data-description="tool-patches-file"]').text();
        expect(text).toContain("Matched by cleaned 1.0");
        expect(text).not.toContain("no fixed version known");
    });

    it("opens the file named in the route", async () => {
        const { files } = await mountPatches(overviewFor("off"), {
            collection: "test-patches",
            path: "patches/_local/cleaned/1.0.yml",
        });
        expect(files).toEqual([{ collection: "test-patches", path: "patches/_local/cleaned/1.0.yml" }]);
    });
});
