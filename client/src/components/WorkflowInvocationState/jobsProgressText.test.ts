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

    it("says how many jobs failed while others still run", () => {
        expect(jobsProgressText(summaryWithStates({ running: 1, error: 1 }), true)).toBe(
            "1 failed, 1 of 2 jobs finished.",
        );
    });

    it("tells deleted jobs from failed ones", () => {
        expect(jobsProgressText(summaryWithStates({ ok: 1, error: 1, deleted: 2 }), true)).toBe(
            "1 failed, 2 deleted, 4 of 4 jobs finished.",
        );
    });

    it("says how many jobs are paused when none failed, for example over quota", () => {
        expect(jobsProgressText(summaryWithStates({ ok: 1, paused: 2 }), true)).toBe("2 paused, 1 of 3 jobs finished.");
    });

    it("doesn't mention failures when jobs were only deleted", () => {
        expect(jobsProgressText(summaryWithStates({ ok: 5, deleted: 3 }), true)).toBe(
            "3 deleted, 8 of 8 jobs finished.",
        );
    });
});
