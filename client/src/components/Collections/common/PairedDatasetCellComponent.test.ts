import { getLocalVue } from "@tests/vitest/helpers";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia } from "pinia";
import { describe, expect, it, vi } from "vitest";

import { usePairingDatasetTargetsStore } from "@/stores/collectionBuilderItemsStore";

import PairedDatasetCellComponent from "./PairedDatasetCellComponent.vue";

function mountPairedCell() {
    const context = { pinia: createPinia(), onSwap: vi.fn(), onUnpair: vi.fn() };
    const value = {
        forward: { id: "f", hid: 1, name: "reads_1.fastq" },
        reverse: { id: "r", hid: 2, name: "reads_2.fastq" },
    };
    const wrapper = mount(PairedDatasetCellComponent as object, {
        props: { params: { context, value } },
        global: getLocalVue(),
    });
    return { wrapper, context, value };
}

function mountUnpairedCell({ showExtension = false } = {}) {
    const pinia = createPinia();
    usePairingDatasetTargetsStore(pinia).setShowElementExtension(() => showExtension);
    const value = { unpaired: { id: "u", hid: 3, name: "leftover.fastq", extension: "fastqsanger" } };
    return mount(PairedDatasetCellComponent as object, {
        props: { params: { context: { pinia }, value } },
        global: getLocalVue(),
    });
}

/** The text of the direction, hid and name in each of the cell's lines. */
function lineParts(wrapper: VueWrapper) {
    return wrapper
        .findAll(".text-container > *")
        .map((line) => line.findAll(".direction, .dataset-hid, .dataset-name").map((part) => part.text()));
}

/** The lines of the cell that show a dataset. */
function datasetLines(wrapper: VueWrapper) {
    return wrapper.findAll(".text-container > *").filter((line) => line.find(".dataset-name").exists());
}

function datasetLineTitles(wrapper: VueWrapper) {
    return datasetLines(wrapper).map((line) => line.attributes("title"));
}

describe("PairedDatasetCellComponent", () => {
    it("labels a pair's forward and reverse datasets", () => {
        const { wrapper } = mountPairedCell();
        expect(wrapper.find("[data-description='forward dataset name']").text()).toBe("reads_1.fastq");
        expect(wrapper.find("[data-description='reverse dataset name']").text()).toBe("reads_2.fastq");
        expect(lineParts(wrapper)).toEqual([
            ["FORWARD", "1:", "reads_1.fastq"],
            ["REVERSE", "2:", "reads_2.fastq"],
        ]);
    });

    it("labels an unpaired dataset", () => {
        const wrapper = mountUnpairedCell();
        expect(lineParts(wrapper)).toEqual([["UNPAIRED"], ["3:", "leftover.fastq"]]);
    });

    it("gives each line the dataset's full name as a tooltip, since a narrow column cuts the line short", () => {
        expect(datasetLineTitles(mountPairedCell().wrapper)).toEqual(["reads_1.fastq", "reads_2.fastq"]);
        expect(datasetLineTitles(mountUnpairedCell())).toEqual(["leftover.fastq"]);
    });

    it("adds the extension to an unpaired dataset's tooltip when the cell shows it", () => {
        const wrapper = mountUnpairedCell({ showExtension: true });
        expect(datasetLines(wrapper).map((line) => line.text().replace(/\s+/g, " "))).toEqual([
            "3: leftover.fastq (fastqsanger)",
        ]);
        expect(datasetLineTitles(wrapper)).toEqual(["leftover.fastq (fastqsanger)"]);
    });

    it("swaps the pair from the swap button", async () => {
        const { wrapper, context, value } = mountPairedCell();
        await wrapper.find("button[title='Swap forward and reverse']").trigger("click");
        expect(context.onSwap).toHaveBeenCalledWith(value);
    });

    it("unpairs the pair from the unpair button", async () => {
        const { wrapper, context, value } = mountPairedCell();
        await wrapper.find("button[title='Unpair']").trigger("click");
        expect(context.onUnpair).toHaveBeenCalledWith(value);
    });
});
