import { describe, expect, it } from "vitest";

import { getStepStateFromJobStates } from "./useInvocationGraph";

describe("getStepStateFromJobStates", () => {
    it.each([
        { jobStates: ["new"], state: "new" },
        { jobStates: ["waiting"], state: "queued" },
        { jobStates: ["ok", "new"], state: "queued" },
        { jobStates: ["deleting", "queued"], state: "queued" },
        { jobStates: ["ok", "queued", "stop"], state: "running" },
        { jobStates: ["ok", "queued", "running"], state: "running" },
        { jobStates: ["ok", "new", "paused"], state: "paused" },
        { jobStates: ["ok", "deleting"], state: "deleted" },
        { jobStates: ["ok", "deleted"], state: "deleted" },
    ])("is $state for jobs that are $jobStates", ({ jobStates, state }) => {
        expect(getStepStateFromJobStates(jobStates)).toBe(state);
    });

    it("leaves the state open for a step without jobs, whose collection may be empty", () => {
        expect(getStepStateFromJobStates([])).toBeUndefined();
    });
});
