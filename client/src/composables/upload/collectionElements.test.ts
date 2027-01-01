import { describe, expect, it, vi } from "vitest";

import { buildCollectionElements } from "./collectionElements";

function build(names: string[], collectionType: "list" | "list:paired") {
    const ids = names.map((_, index) => `id_${index}`);
    return buildCollectionElements(
        names.map((name) => ({ name })),
        ids,
        collectionType,
    );
}

describe("buildCollectionElements", () => {
    it("makes one list element per dataset", () => {
        expect(build(["a.sf", "b.sf"], "list")).toEqual([
            { name: "a.sf", src: "hda", id: "id_0" },
            { name: "b.sf", src: "hda", id: "id_1" },
        ]);
    });

    it("pairs consecutive datasets and skips one that is left over", () => {
        const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
        const elements = build(["a_R1.fq", "a_R2.fq", "b_R1.fq", "b_R2.fq", "c_R1.fq"], "list:paired");
        expect(elements).toEqual(
            ["a", "b"].map((name, index) => ({
                collection_type: "paired",
                src: "new_collection",
                name,
                element_identifiers: [
                    { name: "forward", src: "hda", id: `id_${2 * index}` },
                    { name: "reverse", src: "hda", id: `id_${2 * index + 1}` },
                ],
            })),
        );
        expect(warn).toHaveBeenCalledWith("Skipping unpaired file at index 4: c_R1.fq");
        warn.mockRestore();
    });

    it("gives every pair a different name", () => {
        const names = ["a", "a", "a", "b"].flatMap((name) => [`${name}_R1.fq`, `${name}_R2.fq`]);
        expect(build(names, "list:paired").map(({ name }) => name)).toEqual(["a", "a_1", "a_2", "b"]);
    });

    it("keeps the name of a pair that comes up once", () => {
        const names = ["a", "a", "a_1"].flatMap((name) => [`${name}_R1.fq`, `${name}_R2.fq`]);
        expect(build(names, "list:paired").map(({ name }) => name)).toEqual(["a", "a_2", "a_1"]);
    });
});
