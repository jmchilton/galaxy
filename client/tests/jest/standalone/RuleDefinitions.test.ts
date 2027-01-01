import RuleDefs from "@/components/RuleBuilder/rule-definitions";

import SPEC_TEST_CASES from "./rules_dsl_spec.yml";

function applyRules(rules: Array<any>, data: Array<Array<string>>, sources: Array<unknown>) {
    const columns = Array(data[0]?.length).fill("new");
    return RuleDefs.applyRules(data, sources, columns, rules);
}

interface State {
    data: Array<Array<string>>;
    sources: Array<number>;
}

interface SpecTestCase {
    doc?: string;
    rules: Array<any>;
    error?: boolean;
    initial?: State;
    final?: State;
}

function itShouldConform(specTestCase: SpecTestCase, i: number) {
    let doc = "";
    if (specTestCase.doc) {
        doc = " - " + specTestCase.doc;
    }
    it(`should pass conformance test case ${i} (from rules_dsl_spec.yml) ${doc}`, () => {
        expect(specTestCase).toHaveProperty("rules");
        const expectError = specTestCase.error;
        if (specTestCase.initial) {
            if (!expectError) {
                expect(specTestCase).toHaveProperty("final");
            }
            const result = applyRules(specTestCase.rules, specTestCase.initial.data, specTestCase.initial.sources);
            expect(result.ruleStatuses.some(({ error }) => error)).toBe(Boolean(expectError));
            if (!expectError) {
                const finalSources = specTestCase.final?.sources;
                expect(result.data).toEqual(specTestCase.final?.data);
                if (result.data[0]) {
                    // Without rows, this list is all that tells what columns there are.
                    expect(result.columns).toHaveLength(result.data[0].length);
                }
                if (finalSources !== undefined) {
                    expect(result.sources).toEqual(finalSources);
                }
            }
        } else {
            expect(expectError).toBe(true);
            // TODO: test these...
        }
    });
}

describe("Rules DSL", () => {
    for (const [i, testCaseJson] of Object.entries(SPEC_TEST_CASES)) {
        const testCase: SpecTestCase = testCaseJson as SpecTestCase;
        itShouldConform(testCase, parseInt(i));
    }

    it("should report a rule that throws as failed", () => {
        const logged = jest.spyOn(console, "error").mockImplementation(() => {});

        // Pasted tables have no metadata.
        const { ruleStatuses } = applyRules([{ type: "add_column_metadata", value: "name" }], [["link1"]], [null]);

        expect(ruleStatuses).toEqual([{ error: "This rule can't be applied to this data." }]);
        expect(logged).toHaveBeenCalled();
        logged.mockRestore();
    });
});
