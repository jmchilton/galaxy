/** Moves the keyboard focus between a step in the graph and its settings, which are far apart in the Tab order. */

export const STEP_SETTINGS_ID = "step-settings";

export function stepButtonId(stepId: number) {
    return `open-step-${stepId}`;
}

export function focusStepButton(stepId: number) {
    document.getElementById(stepButtonId(stepId))?.focus({ preventScroll: true });
}

export function focusStepSettings() {
    document.getElementById(STEP_SETTINGS_ID)?.focus({ preventScroll: true });
}
