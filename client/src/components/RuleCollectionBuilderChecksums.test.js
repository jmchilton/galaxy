import { createTestingPinia } from "@pinia/testing";
import { shallowMount } from "@vue/test-utils";
import flushPromises from "flush-promises";
import { getLocalVue } from "tests/jest/helpers";

import { useServerMock } from "@/api/client/__mocks__";

import RuleCollectionBuilder from "./RuleCollectionBuilder.vue";

jest.mock("app", () => ({
    getGalaxyInstance: () => ({ currHistoryPanel: { model: { id: "history-1" } } }),
}));

const { server, http } = useServerMock();

describe("RuleCollectionBuilder checksums", () => {
    let payload;

    beforeEach(() => {
        server.use(
            http.get("/api/datatypes", ({ response }) => response(200).json([])),
            http.get("/api/genomes", ({ response }) => response(200).json([])),
            http.post("/api/tools/fetch", async ({ request, response }) => {
                payload = await request.json();
                return response(200).json({ jobs: [{ id: "job-1" }] });
            }),
        );
    });

    /** The datasets that are requested for a table with a link and a checksum in each row. */
    async function requestedDatasets(checksumColumnType, checksums) {
        const wrapper = shallowMount(RuleCollectionBuilder, {
            localVue: getLocalVue(),
            pinia: createTestingPinia({ createSpy: jest.fn }),
            propsData: {
                elementsType: "raw",
                importType: "datasets",
                gridImplementation: "ag",
                initialElements: checksums.map((checksum, index) => [`https://example.org/${index}.txt`, checksum]),
                initialMapping: [
                    { type: "url", columns: [0] },
                    { type: checksumColumnType, columns: [1] },
                ],
            },
        });
        wrapper.vm.attemptCreate();
        await flushPromises();
        return payload.targets[0].elements;
    }

    it("sends the checksum of each file", async () => {
        const datasets = await requestedDatasets("hash_md5", ["abc", "def"]);

        expect(datasets.map(({ hashes }) => hashes)).toEqual([
            [{ hash_function: "MD5", hash_value: "abc" }],
            [{ hash_function: "MD5", hash_value: "def" }],
        ]);
    });

    it.each([
        ["hash_sha1", "SHA-1"],
        ["hash_sha256", "SHA-256"],
        ["hash_sha512", "SHA-512"],
    ])("sends a %s column with the API's name for the hash function", async (checksumColumnType, hashFunction) => {
        const [dataset] = await requestedDatasets(checksumColumnType, ["abc"]);

        expect(dataset.hashes).toEqual([{ hash_function: hashFunction, hash_value: "abc" }]);
    });

    it("sends no checksum for a blank cell", async () => {
        const datasets = await requestedDatasets("hash_md5", ["abc", "", " "]);

        expect(datasets.map(({ hashes }) => hashes)).toEqual([
            [{ hash_function: "MD5", hash_value: "abc" }],
            undefined,
            undefined,
        ]);
    });
});
