<script setup lang="ts">
import { faCheck, faSpinner } from "@fortawesome/free-solid-svg-icons";
import { FontAwesomeIcon } from "@fortawesome/vue-fontawesome";
import { BCard, BCardBody, BCardTitle } from "bootstrap-vue";
import { computed } from "vue";

import { useMarkdown } from "@/composables/markdown";

import type { WizardReturnType, WizardStep } from "./useWizard";

interface Props {
    /**
     * The wizard stepper object.
     *
     * **Must be created using the `useWizard` composable.**
     */
    use?: WizardReturnType;

    /**
     * The title of the wizard.
     *
     * This is displayed at the top of the wizard.
     *
     * The default component can be replaced by a slot named `header` or it can be excluded
     * as a property to skip the wizard all together.
     *
     * @default ""
     */
    title?: string;

    /**
     * Optional description of the wizard.
     *
     * This is displayed below the title. It supports Markdown.
     *
     * The default description behavior can be replaced by a slot named `description`.
     */
    description?: string;

    /**
     * The label for the submit button.
     *
     * @default "Submit"
     */
    submitButtonLabel?: string;

    /**
     * Whether the wizard is busy.
     *
     * When the wizard is busy, the navigation buttons are disabled and
     * a spinner is shown on the current step.
     *
     * @default false
     */
    isBusy?: boolean;

    /**
     * The component to use as the container for the wizard.
     *
     * Can be either a BootstrapVue card or a div.
     *
     * @default "BCard"
     */
    containerComponent?: "BCard" | "div";
}

const props = withDefaults(defineProps<Props>(), {
    use: undefined,
    title: undefined,
    description: undefined,
    submitButtonLabel: "Submit",
    isBusy: false,
    containerComponent: "BCard",
});

const { renderMarkdown } = useMarkdown({ openLinksInNewPage: true });

const emit = defineEmits(["submit"]);

/** The steps that apply, in order. */
const visibleSteps = computed(() => {
    const steps: [string, WizardStep][] = Object.entries(props.use.steps.value);
    return steps.map(([id, step]) => ({ id, step })).filter(({ step }) => !step.isSkippable());
});

const nextStep = computed(() => visibleSteps.value.find(({ id }) => props.use.isBefore(id)));

const previousStep = computed(() => visibleSteps.value.filter(({ id }) => props.use.isAfter(id)).at(-1));

function goNext() {
    if (props.use.current.value.isValid()) {
        if (nextStep.value) {
            props.use.goTo(nextStep.value.id);
        } else {
            emit("submit");
        }
    }
}

function goBack() {
    if (previousStep.value) {
        props.use.goTo(previousStep.value.id);
    }
}

function allStepsBeforeAreValid(position: number): boolean {
    return visibleSteps.value.slice(0, position).every(({ step }) => step.isValid());
}

const bodyStyle = computed(() => {
    const width = props.use.current.value.width;
    if (width) {
        return { width: width };
    } else {
        return {};
    }
});
</script>

<template>
    <component :is="props.containerComponent" class="wizard-container">
        <slot name="header">
            <BCardTitle v-if="title">
                <h2>{{ title }}</h2>
            </BCardTitle>
        </slot>

        <slot name="description">
            <div v-if="props.description" v-html="renderMarkdown(props.description)" />
        </slot>

        <BCardBody v-if="props.use?.steps?.value" class="wizard">
            <BCard>
                <BCardBody class="wizard-steps">
                    <div v-for="({ id, step }, position) in visibleSteps" :key="id" class="wizard-step">
                        <button
                            class="step-number"
                            :class="{ active: props.use.isCurrent(id), done: props.use.isAfter(id) }"
                            :disabled="(!allStepsBeforeAreValid(position) && props.use.isBefore(id)) || isBusy"
                            @click="props.use.goTo(id)">
                            <FontAwesomeIcon v-if="props.use.isAfter(id)" :icon="faCheck" />
                            <FontAwesomeIcon v-else-if="!nextStep && isBusy" :icon="faSpinner" spin />
                            <span v-else>{{ position + 1 }}</span>
                        </button>
                        <div class="step-label" v-text="step.label" />
                        <div class="step-line" :class="{ fill: props.use.isAfter(id) }"></div>
                    </div>
                </BCardBody>
            </BCard>

            <div class="step-content">
                <span class="h-md step-instructions" v-text="props.use.current.value.instructions" />

                <div class="step-body w-100" :style="bodyStyle">
                    <slot>
                        <p>
                            Missing body for step <b>{{ props.use.current.value.label }}</b>
                        </p>
                    </slot>
                </div>
            </div>
            <div class="wizard-actions">
                <div class="wizard-actions-left">
                    <slot name="cancel-button" />
                    <button v-if="!props.use.isFirst.value" class="go-back-btn" :disabled="isBusy" @click="goBack">
                        Back
                    </button>
                </div>

                <button
                    class="go-next-btn"
                    :disabled="!props.use.current.value.isValid() || isBusy"
                    :class="!nextStep ? 'btn-primary' : ''"
                    @click="goNext">
                    {{ !nextStep ? submitButtonLabel : "Next" }}
                </button>
            </div>
        </BCardBody>
    </component>
</template>

<style lang="scss">
@import "@/style/scss/theme/blue.scss";

.wizard {
    padding: 0;

    .wizard-steps {
        padding: 0;
        margin: 0;
        display: flex;
        flex-wrap: wrap;
        row-gap: 0.5rem;
    }

    .wizard-step {
        flex: 1 1 auto;
        padding: 0;
        margin: 0;
        display: grid;
        grid-template-columns: 50px minmax(min-content, max-content) auto;
        grid-template-rows: auto;
        grid-template-areas: "number label line";
        justify-items: center;

        .step-number {
            border-radius: 50%;
            width: 40px;
            height: 40px;
            background-color: $brand-secondary;
            justify-content: center;
            align-items: center;
            font-size: 1rem;
            grid-area: number;

            &.active {
                background-color: $brand-primary;
                color: white;
            }

            &.done {
                background-color: $brand-success;
                color: white;
            }
        }

        .step-label {
            align-self: center;
            grid-area: label;
            text-align: center;
        }

        .step-line {
            margin-left: 5px;
            align-self: center;
            grid-area: line;
            width: 0;
            height: 4px;
            background-color: $brand-primary;

            &.fill {
                width: calc(100% - 5px);
                transform-origin: left;
                transition: width 0.2s;
            }
        }

        &:last-child {
            flex: 0 1 auto;
        }
    }

    .step-content {
        padding: 1rem 1rem 0rem 1rem;
        display: flex;
        flex-direction: column;
        align-items: center;

        .step-instructions {
            margin-top: 0rem;
            margin-bottom: 1rem;
        }

        .step-body {
            display: flex;
            flex-direction: column;
            align-items: center;
        }
    }

    // Cards share a row while each can be this wide, then wrap.
    .card-deck {
        row-gap: 1rem;

        > .card {
            flex: 1 1 110px;
        }
    }

    .wizard-actions {
        padding: 1rem 1rem 0rem 1rem;
        display: flex;
        justify-content: space-between;
        align-items: center;

        .wizard-actions-left {
            display: flex;
            gap: 0.5rem;
            align-items: center;
        }
    }

    .wizard-selection-card {
        border-width: 3px;
        text-align: center;

        .card-header {
            border-radius: 0;
        }

        &:hover {
            border-color: lighten($brand-primary, 20%);
            cursor: pointer;
        }
    }
}
</style>
