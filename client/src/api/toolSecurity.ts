import type { components, GalaxyApiPaths } from "@/api";
import { GalaxyApi } from "@/api";
import { rethrowSimple } from "@/utils/simple-error";

export type ToolSecurityOverview = components["schemas"]["ToolSecurityOverview"];
export type ToolAssessment = components["schemas"]["ToolAssessment"];
export type ToolPatchFileView = components["schemas"]["ToolPatchFileView"];
export type PatchState = components["schemas"]["PatchState"];
export type FindingModel = components["schemas"]["FindingModel"];
export type ToolSecurityListQuery = NonNullable<
    GalaxyApiPaths["/api/admin/tool_security/tools"]["get"]["parameters"]["query"]
>;

/** The review mode, tool patch collections and rule and code descriptions; with ``summary``, counts over all tools. */
export async function fetchToolSecurityOverview(summary = true): Promise<ToolSecurityOverview> {
    const { data, error } = await GalaxyApi().GET("/api/admin/tool_security", { params: { query: { summary } } });
    if (error) {
        rethrowSimple(error);
    }
    return data;
}

/** The assessment of every loaded tool version matching the filters; no review runs. */
export async function fetchToolAssessments(query: ToolSecurityListQuery = {}): Promise<ToolAssessment[]> {
    const { data, error } = await GalaxyApi().GET("/api/admin/tool_security/tools", { params: { query } });
    if (error) {
        rethrowSimple(error);
    }
    return data;
}

/** The assessment of one tool with a review run now. Tool ids may be guids: they go in the query. */
export async function fetchToolAssessment(toolId: string, toolVersion?: string | null): Promise<ToolAssessment> {
    const query: { tool_id: string; tool_version?: string } = { tool_id: toolId };
    if (toolVersion) {
        query.tool_version = toolVersion;
    }
    const { data, error } = await GalaxyApi().GET("/api/admin/tool_security/tool", { params: { query } });
    if (error) {
        rethrowSimple(error);
    }
    return data;
}

/** One tool patch file that a loaded tool matched. */
export async function fetchToolPatchFile(collection: string, path: string): Promise<ToolPatchFileView> {
    const { data, error } = await GalaxyApi().GET("/api/admin/tool_patches/file", {
        params: { query: { collection, path } },
    });
    if (error) {
        rethrowSimple(error);
    }
    return data;
}

/** The detail page route of a tool version. */
export function toolSecurityDetailRoute(toolId: string, toolVersion?: string | null) {
    const query: Record<string, string> = { tool_id: toolId };
    if (toolVersion) {
        query.tool_version = toolVersion;
    }
    return { path: "/admin/tool_security/tool", query };
}
