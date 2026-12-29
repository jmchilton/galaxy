import { useMediaQuery } from "@vueuse/core";
import type { ZoomTransform } from "d3-zoom";
import { computed, nextTick, type Ref, ref, watch } from "vue";

import type { Step } from "@/stores/workflowStepStore";

import { STEP_FORM_SHEET } from "../modules/stepFormSheet";

interface StepSize {
    width: number;
    height: number;
}

interface WorkflowCanvas {
    $el: unknown;
    panBy: (delta: { x: number; y: number }) => void;
}

interface CompactStepEditingOptions {
    isCompact: Readonly<Ref<boolean>>;
    activeNodeId: Ref<number | null>;
    activeStep: Readonly<Ref<Step | null | undefined>>;
    readmeActive: Readonly<Ref<boolean>>;
    transform: Readonly<Ref<ZoomTransform>>;
    stepSize: (stepId: number) => StepSize | undefined;
    canvas: Readonly<Ref<WorkflowCanvas | null>>;
}

/**
 * Editing the selected step of the workflow editor. On a compact viewport a tap on a step selects
 * it, and its form opens from the bar of the selected step: the form covers part of the canvas, and
 * a tap can as well be meant for a connection. Elsewhere the form opens with the selection.
 */
export function useCompactStepEditing({
    isCompact,
    activeNodeId,
    activeStep,
    readmeActive,
    transform,
    stepSize,
    canvas,
}: CompactStepEditingOptions) {
    const stepFormOpen = ref(false);
    watch(activeNodeId, () => {
        stepFormOpen.value = false;
    });

    const showStepForm = computed(() => Boolean(activeStep.value) && (!isCompact.value || stepFormOpen.value));
    const showStepActionBar = computed(
        () => isCompact.value && Boolean(activeStep.value) && !stepFormOpen.value && !readmeActive.value,
    );
    const isLandscape = useMediaQuery("(orientation: landscape)");

    async function openStepForm() {
        const step = activeStep.value;
        if (!step) {
            return;
        }
        stepFormOpen.value = true;
        // the bar gives its room back to the canvas before the form is placed on it
        await nextTick();
        revealBesideStepForm(step);
    }

    function closeStepForm() {
        if (isCompact.value) {
            // back to the selected step
            stepFormOpen.value = false;
        } else {
            activeNodeId.value = null;
        }
    }

    /** Moves the canvas so that the step is in the part of it that its form leaves uncovered. */
    function revealBesideStepForm(step: Step) {
        const canvasElement = canvas.value?.$el;
        const size = stepSize(step.id);
        if (!(canvasElement instanceof HTMLElement) || !size || !step.position) {
            return;
        }
        const margin = 12;
        const free = isLandscape.value
            ? {
                  width: canvasElement.clientWidth * (1 - STEP_FORM_SHEET.landscapeWidth),
                  height: canvasElement.clientHeight,
              }
            : {
                  width: canvasElement.clientWidth,
                  height: canvasElement.clientHeight * (1 - STEP_FORM_SHEET.portraitHeight),
              };
        const { x, y, k } = transform.value;
        const shown = {
            left: x + step.position.left * k,
            top: y + step.position.top * k,
            width: size.width * k,
            height: size.height * k,
        };
        // centered where it fits, and from its top left corner where it does not
        const target = {
            left: Math.max(margin, (free.width - shown.width) / 2),
            top: Math.max(margin, (free.height - shown.height) / 2),
        };
        const isInView =
            shown.left >= margin &&
            shown.top >= margin &&
            shown.left + shown.width <= free.width - margin &&
            shown.top + shown.height <= free.height - margin;
        if (!isInView) {
            canvas.value?.panBy({ x: (target.left - shown.left) / k, y: (target.top - shown.top) / k });
        }
    }

    return { showStepForm, showStepActionBar, openStepForm, closeStepForm };
}
