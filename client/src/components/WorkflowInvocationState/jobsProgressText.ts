import type { InvocationJobsSummary } from "@/api/invocations";

import { deletedCount, failedCount, jobCount, numTerminal } from "./util";

/** The text on an invocation's jobs progress bar */
export function jobsProgressText(jobSummary: InvocationJobsSummary | null, schedulingTerminal: boolean): string {
    if (jobSummary === null) {
        return "No jobs summary available yet.";
    }

    const progress = `${numTerminal(jobSummary)} of ${jobCount(jobSummary)} jobs`;
    const failed = failedCount(jobSummary);
    const deleted = deletedCount(jobSummary);

    const unsuccessful: string[] = [];
    if (failed) {
        unsuccessful.push(`${failed} failed`);
    }
    if (deleted) {
        unsuccessful.push(`${deleted} deleted`);
    }

    // Failures come first because a narrow progress bar cuts off the end of its text
    let text = unsuccessful.length ? `${unsuccessful.join(", ")}, ${progress} finished` : `${progress} complete`;
    if (!schedulingTerminal) {
        text += " (total number of jobs will change until all steps fully scheduled)";
    }
    return `${text}.`;
}
