import type { InvocationJobsSummary } from "@/api/invocations";
import { getHeaderClass, type GraphStep, iconClasses } from "@/composables/useInvocationGraph";

import { failedCount } from "./util";

/**
 * The graph step for a subworkflow step with failed or deleted jobs, to show it like a tool step with such jobs.
 * `useInvocationGraph` only gives subworkflow steps their scheduling state, such as "queued".
 */
export function failedSubworkflowStep(graphStep: GraphStep, jobsSummary: InvocationJobsSummary): GraphStep {
    const state = failedCount(jobsSummary) ? "error" : "deleted";
    return { ...graphStep, state, headerClass: getHeaderClass(state), headerIcon: iconClasses[state]?.icon };
}
