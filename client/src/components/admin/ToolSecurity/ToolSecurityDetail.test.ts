import { getLocalVue } from "@tests/vitest/helpers";
import { mount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { describe, expect, it } from "vitest";

import { useServerMock } from "@/api/client/__mocks__";
import type { PatchState, ToolAssessment } from "@/api/toolSecurity";

import {
    appliedWithAdvisory,
    assessment,
    exposedState,
    FAILED_CHECKS,
    finding,
    overviewFor,
    patchState,
    UNREADABLE_CHECKS,
} from "./testData";

import ToolSecurityDetail from "./ToolSecurityDetail.vue";

const { server, http } = useServerMock();

const GUID = "toolshed.example.org/repos/owner/repo/cleaned/1.0";

async function mountDetail(tool: ToolAssessment, props: Record<string, string> = { toolId: tool.tool_id }) {
    const queries: Record<string, string>[] = [];
    const overviews: Record<string, string>[] = [];
    server.use(
        http.get("/api/admin/tool_security", ({ request, response }) => {
            overviews.push(Object.fromEntries(new URL(request.url).searchParams));
            return response(200).json({ ...overviewFor("refusing"), summary: null });
        }),
        http.get("/api/admin/tool_security/tool", ({ request, response }) => {
            queries.push(Object.fromEntries(new URL(request.url).searchParams));
            return response(200).json(tool);
        }),
    );
    const wrapper = mount(ToolSecurityDetail as object, { global: getLocalVue(), props });
    await flushPromises();
    return { wrapper, queries, overviews };
}

const REVIEWED = assessment({
    review: {
        tool_id: "unsafe",
        max_severity: "high",
        findings: [finding("option-injection", "low"), finding("shell-injection", "high")],
        codes: [{ code: "uncheckable-rewrites", reason: "its templates change values with decode" }],
        uncheckable_locations: { command: "parts of it were not analysed" },
        unanalyzed: [],
    },
});

describe("ToolSecurityDetail", () => {
    it("shows the advisory an applied patch leaves open", async () => {
        const { wrapper } = await mountDetail(
            assessment({ tool_id: "partly_fixed", patches: [appliedWithAdvisory()] }),
        );
        const advisory = wrapper.find('[data-description="tool-security-patch-advisory"]');
        expect(advisory.text().replace(/\s+/g, " ")).toContain(
            "Advisory partial_fix (vulnerable: true), still open after the patch: The patch fixes part of the hole.",
        );
    });

    it("shows a mismatch's advisory without calling it open after the patch", async () => {
        const mismatch = {
            ...patchState("mismatch"),
            advisory: { code: "revision_mismatch", action: "update_revision", vulnerable: "unknown" },
        } as const;
        const { wrapper } = await mountDetail(assessment({ tool_id: "drifted", patches: [mismatch] }));
        const advisory = wrapper.find('[data-description="tool-security-patch-advisory"]');
        expect(advisory.text()).toContain("Advisory revision_mismatch (vulnerable: unknown)");
        expect(advisory.text()).not.toContain("still open after the patch");
    });

    it("shows what a collection's failing checks find, and checks that pass", async () => {
        const passed = { ...patchState("applied"), checks: "passed" } as const;
        const { wrapper } = await mountDetail(
            assessment({ tool_id: "exposed_tool", patches: [passed, exposedState()] }),
        );
        const states = wrapper.findAll('[data-description="tool-security-patch-state"]');
        expect(states[0]!.find('[data-description="tool-security-patch-checks"]').text()).toBe(
            "Its checks pass on this tool.",
        );
        expect(states[1]!.find('[data-badge-type="patch"]').attributes("data-badge-value")).toBe("exposed");
        expect(states[1]!.find('[data-description="tool-security-patch-checks"]').text()).toBe(
            `Its checks find in this tool: ${FAILED_CHECKS.join(" ")}`,
        );
    });

    it("says a mismatch whose checks pass was fixed some other way", async () => {
        const mismatch = { ...patchState("mismatch"), checks: "passed" } as const;
        const { wrapper } = await mountDetail(assessment({ tool_id: "fixed_otherwise", patches: [mismatch] }));
        expect(wrapper.find('[data-description="tool-security-patch-checks"]').text()).toBe(
            "Its checks pass on this tool: fixed some other way.",
        );
    });

    it("lists the checks this Galaxy can't read, which don't run, without calling the tool fixed", async () => {
        const unreadable: PatchState = {
            ...patchState("mismatch"),
            checks: "unreadable",
            unreadable_checks: [...UNREADABLE_CHECKS],
        };
        const exposed = { ...exposedState(), unreadable_checks: [UNREADABLE_CHECKS[1]!] };
        const { wrapper } = await mountDetail(assessment({ tool_id: "later_checks", patches: [unreadable, exposed] }));
        const states = wrapper.findAll('[data-description="tool-security-patch-state"]');
        expect(states[0]!.find('[data-description="tool-security-patch-checks"]').text()).toBe(
            "None of its checks this Galaxy reads fails on this tool.",
        );
        expect(
            states[0]!.find('[data-description="tool-security-patch-unreadable-checks"]').text().replace(/\s+/g, " "),
        ).toBe(
            `Checks this Galaxy can't read, so doesn't run (a later Galaxy runs them): ` +
                `"A check of a type from a later format.", "check 2"`,
        );
        expect(states[1]!.find('[data-description="tool-security-patch-checks"]').text()).toBe(
            `Its checks find in this tool: ${FAILED_CHECKS.join(" ")}`,
        );
        expect(
            states[1]!.find('[data-description="tool-security-patch-unreadable-checks"]').text().replace(/\s+/g, " "),
        ).toContain('"check 2"');
    });

    it("shows no unreadable checks line when every check was read", async () => {
        const passed: PatchState = { ...patchState("applied"), checks: "passed", unreadable_checks: [] };
        const { wrapper } = await mountDetail(assessment({ tool_id: "cleaned", patches: [passed] }));
        expect(wrapper.find('[data-description="tool-security-patch-unreadable-checks"]').exists()).toBe(false);
    });

    it("asks for the tool by query, guid and version included, and for the catalogs without counts", async () => {
        const { queries, overviews } = await mountDetail(assessment({ tool_id: GUID }), {
            toolId: GUID,
            toolVersion: "1.0",
        });
        expect(queries).toEqual([{ tool_id: GUID, tool_version: "1.0" }]);
        expect(overviews).toEqual([{ summary: "false" }]);
    });

    it("lists findings most severe first, with the rule descriptions from the overview", async () => {
        const { wrapper } = await mountDetail(REVIEWED);
        const rules = wrapper.findAll('[data-description="tool-security-finding-rule"]').map((w) => w.text());
        expect(rules).toEqual(["shell-injection", "option-injection"]);
        expect(wrapper.find("#g-table-tool-security-findings").text()).toContain("A value can start another command.");
        const dispositions = wrapper.find('[data-description="tool-security-dispositions"]');
        expect(dispositions.find('[data-badge-type="disposition"]').text()).toBe("refused");
    });

    it("shows what the review cannot decide, with the code descriptions", async () => {
        const { wrapper } = await mountDetail(REVIEWED);
        const codes = wrapper.find('[data-description="tool-security-codes"]').text();
        expect(codes).toContain("uncheckable-rewrites: its templates change values with decode");
        expect(codes).toContain("The templates change values.");
        expect(codes).toContain("unchecked command: parts of it were not analysed");
    });

    it("shows the patch states and what the patches cleared and introduced", async () => {
        const tool = assessment({
            tool_id: "cleaned",
            patches: [patchState("applied")],
            patch_review: {
                before: {
                    findings: [finding("shell-injection", "high")],
                    codes: [],
                    uncheckable_locations: {},
                    unanalyzed: [],
                },
                cleared: [finding("shell-injection", "high")],
                introduced: [],
                notes_added: [],
            },
        });
        const { wrapper } = await mountDetail(tool);
        const state = wrapper.find('[data-description="tool-security-patch-state"]');
        expect(state.find('[data-badge-type="patch"]').text()).toBe("applied");
        expect(state.text()).toContain("galaxyproject/tools-iuc#1");
        expect(state.text()).toContain("Jobs with dots now print underscores.");
        expect(decodeURIComponent(state.find("a").attributes("href") ?? "")).toContain(
            "/admin/tool_patches?collection=test-patches&path=patches/_local/cleaned/1.0.yml",
        );
        expect(wrapper.find('[data-description="tool-security-cleared"]').text()).toContain("shell-injection");
        expect(wrapper.find('[data-description="tool-security-introduced"]').text()).toBe("");
    });

    it("labels a tool the reviews leave out and shows its notes", async () => {
        const tool = assessment({
            status: "excluded",
            exclusion: "it is an interactive tool",
            dispositions: {},
            notes: ["Tools are not reviewed when they load on this server"],
        });
        const { wrapper } = await mountDetail(tool);
        expect(wrapper.find('[data-description="tool-security-status"]').text()).toContain(
            "Not refused: it is an interactive tool.",
        );
        expect(wrapper.text()).toContain("Tools are not reviewed when they load on this server");
        expect(wrapper.find('[data-description="tool-security-patch-review"]').exists()).toBe(false);
    });

    it("re-runs the review", async () => {
        const { wrapper, queries } = await mountDetail(REVIEWED);
        await wrapper.find('[data-description="tool-security-rerun"]').trigger("click");
        await flushPromises();
        expect(queries).toHaveLength(2);
    });
});
