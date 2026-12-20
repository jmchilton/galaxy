import type { PatchState, ToolAssessment, ToolPatchFileView, ToolSecurityOverview } from "@/api/toolSecurity";

export function overviewFor(mode: ToolSecurityOverview["mode"], withPatches = true): ToolSecurityOverview {
    return {
        mode,
        severity: "high",
        review_version: "26.1",
        assessment_format_version: 1,
        tool_patches: withPatches
            ? {
                  collections: [
                      {
                          name: "test-patches",
                          version: "2026.11.25",
                          digest: "abcdef0123456789",
                          path: "/srv/patches",
                          patch_files: 3,
                          matched_files: 2,
                      },
                  ],
                  policy: { reproducibility: "ordinary_inputs", dependency_changes: false },
                  galaxy_series: "26.1",
                  process_state_counts: { applied: 1, mismatch: 1 },
              }
            : null,
        summary: {
            tools: 3,
            by_status: { reviewed: 2, not_reviewed: 1, review_failed: 0, excluded: 0 },
            by_exclusion: {},
            by_disposition: { refused: mode === "refusing" ? 1 : 0, would_refuse: mode === "refusing" ? 0 : 1 },
            with_codes: 1,
            with_outstanding_advisories: 1,
            patch_states: { applied: 1, mismatch: 1 },
        },
        rules: [{ rule: "shell-injection", kind: "vulnerability", description: "A value can start another command." }],
        codes: [{ code: "uncheckable-rewrites", description: "The templates change values." }],
        severities: ["critical", "high", "medium", "low", "info"],
    };
}

export function patchState(state: PatchState["state"], path = "patches/_local/cleaned/1.0.yml"): PatchState {
    return {
        state,
        kind: "security",
        key: "_local/cleaned/1.0",
        collection: { name: "test-patches", version: "2026.11.25" },
        path,
        digest: "d".repeat(64),
        upstream: [{ repo: "galaxyproject/tools-iuc", pr: 1, merge_commit: "0123456789abcdef" }],
        reproducibility: "unusual_inputs",
        reproducibility_doc: "Jobs with dots now print underscores.",
        changes_dependencies: false,
    };
}

// The advisory of a file whose ops applied but leave part of the hole.
export const OPEN_ADVISORY = {
    code: "partial_fix",
    level: "must_fix",
    action: "upgrade",
    fixed_in: "1.1",
    vulnerable: true,
    message: "The patch fixes part of the hole. Upgrade to 1.1 or later.",
} as const;

export function appliedWithAdvisory(): PatchState {
    return { ...patchState("applied"), advisory: { ...OPEN_ADVISORY } };
}

// A collection's checks find what its patch fixes still in the loaded tool.
export const FAILED_CHECKS = ["The text reaches the shell unquoted.", "The label has no validator."];

export function exposedState(path = "patches/_local/exposed/1.0.yml"): PatchState {
    return { ...patchState("exposed", path), checks: "failed", failed_checks: [...FAILED_CHECKS] };
}

// Checks this Galaxy can't read (a later format's): set aside, they don't run; labelled by reason or position.
export const UNREADABLE_CHECKS = ["A check of a type from a later format.", "check 2"];

export function assessment(overrides: Partial<ToolAssessment> = {}): ToolAssessment {
    return {
        tool_id: "unsafe",
        version: "1.0",
        name: "Unsafe",
        status: "reviewed",
        patches: [],
        severities: { "shell-injection": "high" },
        max_severity: "high",
        refused_rules: ["shell-injection"],
        dispositions: { "shell-injection": "refused" },
        codes: [],
        advisories_outstanding: [],
        notes: [],
        ...overrides,
    };
}

export function finding(rule: string, severity: string) {
    return {
        rule,
        kind: "vulnerability" as const,
        severity,
        message: `${rule} message`,
        location: "command",
        line: 2,
        more_lines: [],
        checkable: true,
        params: ["input1"],
        breakout: [],
        requires: [],
        closes: [],
        refs: [{ accessor: "element_identifier", param: "input1" }],
    };
}

export const PATCH_FILE: ToolPatchFileView = {
    collection: "test-patches",
    collection_version: "2026.11.25",
    path: "patches/_local/cleaned/1.0.yml",
    sha256: "e".repeat(64),
    raw: "format_version: 1\nkind: security\n",
    kind: "security",
    upstream: [{ repo: "galaxyproject/tools-iuc", pr: 1, merge_commit: "0123456789abcdef" }],
    reproducibility: "unusual_inputs",
    reproducibility_doc: "Jobs with dots now print underscores.",
    changes_dependencies: false,
    ops: [
        {
            op: "replace_text",
            kind: "security",
            selector: "command",
            old: "echo '$x'",
            new: "echo '$clean_x'",
            occurrences: 1,
        },
    ],
    tools: ["cleaned 1.0"],
    ignored: [],
};
