import { describe, expect, it } from "vitest";

import { getStepStateFromJobStates } from "./useInvocationGraph";

describe("getStepStateFromJobStates", () => {
    it.each([
        { jobStates: ["new"], state: "new" },
        { jobStates: ["ok", "queued", "running"], state: "running" },
        { jobStates: ["ok", "new", "paused"], state: "paused" },
        { jobStates: ["ok", "deleting"], state: "deleted" },
        { jobStates: ["ok", "deleted"], state: "deleted" },
    ])("is $state for jobs that are $jobStates", ({ jobStates, state }) => {
        expect(getStepStateFromJobStates(jobStates)).toBe(state);
    });
});
