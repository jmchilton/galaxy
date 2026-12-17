import { getLocalVue } from "@tests/vitest/helpers";
import { shallowMount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import FormOutput from "./FormOutput.vue";
import FormCard from "@/components/Form/FormCard.vue";
import FormElement from "@/components/Form/FormElement.vue";

const localVue = getLocalVue();
const ASSERT_KEY = "pja__out_1__AssertOutputPresentAction";

function mountFormOutput(formData: object = {}, stepType = "tool") {
    return shallowMount(FormOutput as any, {
        props: {
            outputName: "out_1",
            inputs: [],
            datatypes: [],
            formData,
            step: { id: 0, type: stepType },
        },
        // The card renders the output actions in its body.
        global: { ...localVue, stubs: { FormCard: false } },
    });
}

function requireOutputToggle(wrapper: ReturnType<typeof mountFormOutput>) {
    const toggle = wrapper.findAllComponents(FormElement).find((element) => element.props("id") === ASSERT_KEY);
    expect(toggle).toBeDefined();
    return toggle!;
}

describe("FormOutput", () => {
    it("offers to require the output, off by default", () => {
        const toggle = requireOutputToggle(mountFormOutput());

        expect(toggle.props("type")).toBe("boolean");
        expect(toggle.props("title")).toBe("Require output");
        expect(toggle.props("modelValue")).toBe(false);
    });

    it("offers it only on tool steps, whose jobs check it", () => {
        const wrapper = mountFormOutput({}, "pick_value");

        const ids = wrapper.findAllComponents(FormElement).map((element) => element.props("id"));
        expect(ids).not.toContain(ASSERT_KEY);
    });

    it("shows a required output as required and expanded", () => {
        const wrapper = mountFormOutput({ [ASSERT_KEY]: true });

        expect(requireOutputToggle(wrapper).props("modelValue")).toBe(true);
        expect(wrapper.findComponent(FormCard).props("expanded")).toBe(true);
    });

    it("emits the change of the toggle as a post job action input", async () => {
        const wrapper = mountFormOutput();

        await requireOutputToggle(wrapper).vm.$emit("update:modelValue", true, ASSERT_KEY);

        expect(wrapper.emitted("onInput")).toEqual([[true, ASSERT_KEY]]);
    });
});
