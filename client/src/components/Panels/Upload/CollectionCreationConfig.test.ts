import { getLocalVue } from "@tests/vitest/helpers";
import { mount, type VueWrapper } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import type { UploadMethod } from "@/components/Panels/Upload/types";
import type { CollectionCreationState } from "@/composables/upload/collectionTypes";

import CollectionCreationConfig from "./CollectionCreationConfig.vue";

const doubtfulPairs = '[data-test-id="doubtful-pairs"]';
const pairProblem = '[data-test-id="pair-problem"]';
const numberedFile = '[data-test-id="numbered-list-file"]';

async function mountActive(names: string[], collectionType = "list", uploadMode: UploadMethod = "local-file") {
    const wrapper = mount(CollectionCreationConfig as object, {
        global: getLocalVue(),
        props: { files: names.map((name) => ({ name, uploadMode })) },
    });
    await wrapper.find('[data-test-id="collection-toggle"] input').setValue(true);
    await wrapper.find("#collection-name-input").setValue("My collection");
    await wrapper.find("#collection-type-select").setValue(collectionType);
    return wrapper;
}

function lastState(wrapper: VueWrapper): CollectionCreationState {
    return wrapper.emitted<[CollectionCreationState]>("update:state")!.at(-1)![0];
}

function textsOf(wrapper: VueWrapper, selector: string): string[] {
    return wrapper.findAll(selector).map((found) => found.text().replace(/\s+/g, " "));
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

    it("shows which files become a pair, and its name", async () => {
        const wrapper = await mountActive(["a_1.fq", "a_2.fq", "a_1.fq", "a_2.fq", "b_1.fq"], "list:paired");
        expect(textsOf(wrapper, ".pair-files")).toEqual([
            "Forward a_1.fq +Reverse a_2.fq a",
            "Forward a_1.fq +Reverse a_2.fq a_1",
        ]);
    });

    it("marks and counts the pairs that the names speak against, and still accepts them", async () => {
        const names = ["a_R1.fq", "b_R1.fq", "c_R2.fq", "c_R1.fq", "d_R1.fq", "d_R2.fq"];
        const wrapper = await mountActive(names, "list:paired");
        expect(wrapper.find(doubtfulPairs).text()).toContain("2 of 3 may be wrong");
        expect(textsOf(wrapper, pairProblem)).toEqual([
            "These files may not belong together.",
            "Forward and reverse may be swapped.",
        ]);
        expect(lastState(wrapper).config).toEqual({ name: "My collection", type: "list:paired" });

        await wrapper.find("#collection-type-select").setValue("list");
        expect(wrapper.find(doubtfulPairs).exists()).toBe(false);
    });

    it("names and compares the files of a pair without the numbers of an earlier Galaxy download", async () => {
        const wrapper = await mountActive(["Galaxy5-[a_2].fastq", "Galaxy6-[a_1].fastq"], "list:paired");
        expect(wrapper.find(".pair-files strong").text()).toBe("a");
        expect(textsOf(wrapper, pairProblem)).toEqual(["Forward and reverse may be swapped."]);
    });

    it("shows the numbers that files with the same name get, but only in a list", async () => {
        const wrapper = await mountActive(["quant.sf", "quant.sf", "other.sf"]);
        expect(textsOf(wrapper, numberedFile)).toEqual(["quant.sf quant_1.sf"]);

        await wrapper.find("#collection-type-select").setValue("list:paired");
        expect(textsOf(wrapper, numberedFile)).toEqual([]);
    });

    it("compares the names as the upload cleans them up, and those of library datasets as they are", async () => {
        const names = ["s1/quant.sf", "s2/quant.sf"];
        const uploaded = await mountActive(names);
        expect(textsOf(uploaded, numberedFile)).toEqual(["s2/quant.sf quant_1.sf"]);

        const copied = await mountActive(names, "list", "data-library");
        expect(textsOf(copied, numberedFile)).toEqual([]);
    });
});
