import { getLocalVue } from "@tests/vitest/helpers";
import { mount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { describe, expect, it } from "vitest";

import { useServerMock } from "@/api/client/__mocks__";
import type { ToolAssessment, ToolSecurityOverview } from "@/api/toolSecurity";

import { appliedWithAdvisory, assessment, overviewFor, patchState } from "./testData";

import ToolSecurityList from "./ToolSecurityList.vue";

const { server, http } = useServerMock();

const TOOLS = [
    assessment(),
    assessment({
        tool_id: "toolshed.example.org/repos/owner/repo/cleaned/1.0",
        name: "Cleaned",
        tool_shed_repository: {
            tool_shed: "toolshed.example.org",
            owner: "owner",
            name: "repo",
            changeset_revision: "abc",
        },
        severities: {},
        max_severity: null,
        refused_rules: [],
        dispositions: {},
        patches: [patchState("applied")],
    }),
    assessment({
        tool_id: "excluded",
        name: "Excluded",
        status: "excluded",
        exclusion: "it is an interactive tool",
        severities: {},
        max_severity: null,
        dispositions: {},
        refused_rules: [],
        advisories_outstanding: [patchState("mismatch")],
        patches: [patchState("mismatch")],
    }),
];

async function mountList(overview: ToolSecurityOverview, tools: ToolAssessment[] = TOOLS) {
    const queries: Record<string, string>[] = [];
    server.use(
        http.get("/api/admin/tool_security", ({ response }) => response(200).json(overview)),
        http.get("/api/admin/tool_security/tools", ({ request, response }) => {
            queries.push(Object.fromEntries(new URL(request.url).searchParams));
            return response(200).json(tools);
        }),
    );
    const wrapper = mount(ToolSecurityList as object, { global: getLocalVue() });
    await flushPromises();
    return { wrapper, queries };
}

describe("ToolSecurityList", () => {
    it.each([
        ["refusing", "Jobs of tools with a finding at or above high are refused."],
        ["reporting", "would refuse a tool's jobs if refusal were on; nothing is refused."],
        ["off", "Reviews are not computed at load: enable tool_security_review_static_findings"],
        ["off", "galaxy-tool-security-report -c galaxy.yml writes the findings of every configured tool"],
    ] as const)("explains the %s mode", async (mode, text) => {
        const { wrapper } = await mountList(overviewFor(mode));
        expect(wrapper.find('[data-description="tool-security-mode"]').text().replace(/\s+/g, " ")).toContain(text);
    });

    it("shows counts, rules with their dispositions, patch states and exclusions", async () => {
        const { wrapper } = await mountList(overviewFor("refusing"));
        expect(wrapper.find('[data-count="tools"]').text()).toContain("3");
        expect(wrapper.find('[data-count="refusing"]').text()).toContain("Refused");
        const rows = wrapper.findAll("#g-table-tool-security-table tbody tr");
        expect(rows).toHaveLength(3);
        expect(rows[0]!.find('[data-badge-type="disposition"]').attributes("data-badge-value")).toBe("refused");
        expect(rows[0]!.find('[data-badge-type="severity"]').text()).toBe("high");
        expect(rows[1]!.text()).toContain("owner/repo (abc)");
        expect(rows[1]!.find('[data-badge-type="patch"]').text()).toBe("applied");
        expect(rows[2]!.text()).toContain("not refused: it is an interactive tool");
        expect(rows[2]!.findAll('[data-badge-value="mismatch"]')).toHaveLength(2);
    });

    it("lists the advisory an applied patch leaves open with its code", async () => {
        const partly = assessment({
            tool_id: "partly_fixed",
            name: "Partly fixed",
            patches: [appliedWithAdvisory()],
            advisories_outstanding: [appliedWithAdvisory()],
        });
        const { wrapper } = await mountList(overviewFor("refusing"), [partly]);
        const advisory = wrapper.find('[data-description="tool-security-advisory"]');
        expect(advisory.find('[data-badge-type="patch"]').attributes("data-badge-value")).toBe("applied");
        expect(advisory.text()).toContain("partial_fix");
    });

    it("links each tool to its detail page with the id in the query", async () => {
        const { wrapper } = await mountList(overviewFor("refusing"));
        const link = wrapper.findAll('[data-description="tool-security-tool"]')[1]!;
        const href = decodeURIComponent(link.attributes("href") ?? "");
        expect(href).toContain("/admin/tool_security/tool?tool_id=toolshed.example.org/repos/owner/repo/cleaned/1.0");
        expect(href).toContain("tool_version=1.0");
    });

    it("sends the filters to the server", async () => {
        const { wrapper, queries } = await mountList(overviewFor("reporting"));
        expect(queries).toEqual([{}]);
        await wrapper.find('[data-filter="disposition"]').setValue("would_refuse");
        await wrapper.find('[data-filter="patched"]').setValue("mismatch");
        await wrapper.find('[data-filter="advisories"]').setValue(true);
        await flushPromises();
        expect(queries.at(-1)).toEqual({ disposition: "would_refuse", patched: "mismatch", advisories: "true" });
        expect(wrapper.find('[data-count="refusing"]').text()).toContain("Would refuse");
    });

    it("names the Galaxy version whose analyser made the reviews", async () => {
        const { wrapper } = await mountList(overviewFor("reporting"));
        expect(wrapper.find('[data-description="tool-security-review-version"]').text()).toContain("Galaxy 26.1");
    });

    it("pages a long list", async () => {
        const many = Array.from({ length: 120 }, (_, i) => assessment({ tool_id: `tool_${i}`, name: `Tool ${i}` }));
        const { wrapper } = await mountList(overviewFor("refusing"), many);
        expect(wrapper.findAll("#g-table-tool-security-table tbody tr")).toHaveLength(50);
        expect(wrapper.find("nav[aria-label='Tool pages']").exists()).toBe(true);
    });

    it("shows only the answer to the newest filters", async () => {
        let release: () => void = () => {};
        const slow = new Promise<void>((resolve) => (release = resolve));
        server.use(
            http.get("/api/admin/tool_security", ({ response }) => response(200).json(overviewFor("refusing"))),
            http.get("/api/admin/tool_security/tools", async ({ request, response }) => {
                const status = new URL(request.url).searchParams.get("status");
                if (status === "excluded") {
                    await slow;
                    return response(200).json([TOOLS[2]!]);
                }
                return response(200).json(status ? [TOOLS[0]!] : TOOLS);
            }),
        );
        const wrapper = mount(ToolSecurityList as object, { global: getLocalVue() });
        await flushPromises();
        await wrapper.find('[data-filter="status"]').setValue("excluded");
        await wrapper.find('[data-filter="status"]').setValue("reviewed");
        await flushPromises();
        release();
        await flushPromises();
        const rows = wrapper.findAll("#g-table-tool-security-table tbody tr");
        expect(rows).toHaveLength(1);
        expect(rows[0]!.text()).toContain("Unsafe");
    });

    it("says when no tool matches", async () => {
        const { wrapper } = await mountList(overviewFor("off"), []);
        expect(wrapper.find("#g-table-tool-security-table").text()).toContain("No loaded tool matches these filters.");
    });
});
