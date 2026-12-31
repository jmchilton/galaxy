import { describe, expect, it } from "vitest";

import type { InvocationJobsSummary } from "@/api/invocations";

import { jobsProgressText } from "./jobsProgressText";

function summaryWithStates(states: InvocationJobsSummary["states"]): InvocationJobsSummary {
    return { id: "invocation-id", model: "WorkflowInvocation", populated_state: "ok", states };
}

describe("jobsProgressText", () => {
    it("counts the finished jobs while others still run", () => {
        expect(jobsProgressText(summaryWithStates({ running: 1, ok: 2 }), true)).toBe("2 of 3 jobs complete.");
    });

    it("notes that the total can change until all steps are scheduled", () => {
        expect(jobsProgressText(summaryWithStates({ running: 1, ok: 2 }), false)).toBe(
            "2 of 3 jobs complete (total number of jobs will change until all steps fully scheduled).",
        );
    });
});
