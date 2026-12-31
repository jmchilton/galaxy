import type { InvocationJobsSummary } from "@/api/invocations";

import { jobCount, numTerminal } from "./util";

/** The text on an invocation's jobs progress bar */
export function jobsProgressText(jobSummary: InvocationJobsSummary | null, schedulingTerminal: boolean): string {
    if (jobSummary === null) {
        return "No jobs summary available yet.";
    }

    let text = `${numTerminal(jobSummary)} of ${jobCount(jobSummary)} jobs complete`;
    if (!schedulingTerminal) {
        text += " (total number of jobs will change until all steps fully scheduled)";
    }
    return `${text}.`;
}
