import { getLocalVue } from "@tests/vitest/helpers";
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";
import { defineComponent, h, ref } from "vue";

import { useWizard } from "./useWizard";

import GenericWizard from "./GenericWizard.vue";

/** Mounts a wizard with the steps a, b, c and d, some of them skipped or invalid. */
function mountWizard(options: { skipped?: string[]; invalid?: string[] } = {}) {
    const skipped = ref(options.skipped ?? []);
    const invalid = ref(options.invalid ?? []);

    function step(id: string) {
        return {
            label: `Step ${id}`,
            instructions: `Do ${id}`,
            isValid: () => !invalid.value.includes(id),
            isSkippable: () => skipped.value.includes(id),
        };
    }

    const Host = defineComponent({
        setup(_, { emit }) {
            const use = useWizard({ a: step("a"), b: step("b"), c: step("c"), d: step("d") });
            return () => h(GenericWizard, { props: { use }, on: { submit: () => emit("submit") } });
        },
    });
    const wrapper = mount(Host as object, { localVue: getLocalVue() });

    return {
        skipped,
        shownSteps: () =>
            wrapper
                .findAll(".wizard-step:not(.skipped)")
                .wrappers.map((w) => `${w.find(".step-number").text()} ${w.find(".step-label").text()}`),
        stepButton: (id: string) =>
            wrapper
                .findAll(".wizard-step:not(.skipped)")
                .wrappers.find((w) => w.text().includes(`Step ${id}`))!
                .find("button"),
        instructions: () => wrapper.find(".step-instructions").text(),
        nextLabel: () => wrapper.find(".go-next-btn").text(),
        next: () => wrapper.find(".go-next-btn").trigger("click"),
        back: () => wrapper.find(".go-back-btn").trigger("click"),
        submitted: () => wrapper.emitted("submit")?.length ?? 0,
    };
}

describe("GenericWizard navigation", () => {
    it("numbers only the steps that apply", () => {
        const wizard = mountWizard({ skipped: ["b"] });
        expect(wizard.shownSteps()).toEqual(["1 Step a", "2 Step c", "3 Step d"]);
    });

    it("goes past skipped steps in both directions", async () => {
        const wizard = mountWizard({ skipped: ["b"] });
        await wizard.next();
        expect(wizard.instructions()).toBe("Do c");
        await wizard.next();
        expect(wizard.instructions()).toBe("Do d");
        await wizard.back();
        expect(wizard.instructions()).toBe("Do c");
        await wizard.back();
        expect(wizard.instructions()).toBe("Do a");
    });

    it("submits from the last step that applies", async () => {
        const wizard = mountWizard({ skipped: ["c", "d"] });
        expect(wizard.nextLabel()).toBe("Next");
        await wizard.next();
        expect(wizard.instructions()).toBe("Do b");
        expect(wizard.nextLabel()).toBe("Submit");
        expect(wizard.submitted()).toBe(0);
        await wizard.next();
        expect(wizard.submitted()).toBe(1);
        expect(wizard.instructions()).toBe("Do b");
    });

    it("follows steps that start to apply later", async () => {
        const wizard = mountWizard({ skipped: ["b", "c", "d"] });
        expect(wizard.nextLabel()).toBe("Submit");
        wizard.skipped.value = ["b", "c"];
        await wizard.next();
        expect(wizard.shownSteps()).toHaveLength(2);
        expect(wizard.submitted()).toBe(0);
        expect(wizard.instructions()).toBe("Do d");
    });

    it("jumps ahead only when the steps before are valid or skipped", async () => {
        const wizard = mountWizard({ skipped: ["b"], invalid: ["b", "c"] });
        expect(wizard.stepButton("c").attributes("disabled")).toBeUndefined();
        expect(wizard.stepButton("d").attributes("disabled")).toBe("disabled");
        await wizard.stepButton("c").trigger("click");
        expect(wizard.instructions()).toBe("Do c");
        expect(wizard.stepButton("a").classes()).toContain("done");
        await wizard.next();
        expect(wizard.instructions()).toBe("Do c");
    });
});
