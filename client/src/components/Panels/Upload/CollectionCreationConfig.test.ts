import { getLocalVue } from "@tests/vitest/helpers";
import { mount, type Wrapper } from "@vue/test-utils";
import { describe, expect, it } from "vitest";
import type Vue from "vue";

import type { CollectionCreationState } from "@/composables/upload/collectionTypes";

import CollectionCreationConfig from "./CollectionCreationConfig.vue";

async function mountActive(names: string[], collectionType = "list") {
    const wrapper = mount(CollectionCreationConfig as object, {
        localVue: getLocalVue(),
        propsData: { files: names.map((name) => ({ name })) },
    });
    await wrapper.find('[data-test-id="collection-toggle"] input').setChecked(true);
    await wrapper.find("#collection-name-input").setValue("My collection");
    await wrapper.find("#collection-type-select").setValue(collectionType);
    return wrapper;
}

function lastState(wrapper: Wrapper<Vue>): CollectionCreationState {
    return wrapper.emitted("update:state")!.at(-1)![0];
}

function textsOf(wrapper: Wrapper<Vue>, selector: string): string[] {
    return wrapper.findAll(selector).wrappers.map((found) => found.text().replace(/\s+/g, " "));
}

describe("CollectionCreationConfig", () => {
    it("accepts a named list", async () => {
        const wrapper = await mountActive(["1.bed", "2.bed"]);
        expect(lastState(wrapper)).toEqual({
            config: { name: "My collection", type: "list" },
            validation: { isActive: true, isValid: true, message: "" },
        });
        expect(wrapper.find(".pair-files").exists()).toBe(false);
    });

    it("shows which files become a pair", async () => {
        const wrapper = await mountActive(["a_1.fq", "a_2.fq", "b_1.fq", "b_2.fq"], "list:paired");
        expect(textsOf(wrapper, ".pair-files")).toEqual([
            "Forward a_1.fq +Reverse a_2.fq",
            "Forward b_1.fq +Reverse b_2.fq",
        ]);
    });
});
