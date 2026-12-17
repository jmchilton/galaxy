import { createTestingPinia } from "@pinia/testing";
import {
    emittedArg,
    getLocalVue,
    mockUnprivilegedToolsRequest,
    suppressExpectedErrorMessages,
} from "@tests/vitest/helpers";
import { shallowMount, type VueWrapper } from "@vue/test-utils";
import { BFormTextarea } from "bootstrap-vue";
import flushPromises from "flush-promises";
import { setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, nextTick } from "vue";

import { useServerMock } from "@/api/client/__mocks__";
import type GButton from "@/components/BaseComponents/GButton.vue";
import type GModal from "@/components/BaseComponents/GModal.vue";
import { testDatatypesMapper } from "@/components/Datatypes/test_fixtures";
import { Services } from "@/components/Workflow/services";
import { getWorkflowFull } from "@/components/Workflow/workflows.services";
import { getAppRoot } from "@/onload/loadConfig";
import { useDatatypesMapperStore } from "@/stores/datatypesMapperStore";
import { useUndoRedoStore } from "@/stores/undoRedoStore";
import { getConnectionId, useConnectionStore } from "@/stores/workflowConnectionStore";
import { useWorkflowStateStore } from "@/stores/workflowEditorStateStore";
import { useWorkflowStepStore } from "@/stores/workflowStepStore";

import { DuplicateSelectionAction } from "./Actions/workflowActions";
import { getModule, getVersions, saveWorkflow } from "./modules/services";
import { getFilledDefaults, getStateUpgradeMessages } from "./modules/utilities";

import Index from "./Index.vue";
import RefactorConfirmationModal from "./RefactorConfirmationModal.vue";
import SaveChangesModal from "./SaveChangesModal.vue";
import StateUpgradeModal from "./StateUpgradeModal.vue";
import ActivityBar from "@/components/ActivityBar/ActivityBar.vue";
import GFormInput from "@/components/BaseComponents/Form/GFormInput.vue";
import GAlert from "@/components/BaseComponents/GAlert.vue";
import ChangesIndicator from "@/components/Common/ChangesIndicator.vue";
import WorkflowPanel from "@/components/Panels/WorkflowPanel.vue";
import NodeInspector from "@/components/Workflow/Editor/NodeInspector.vue";
import ReadmeEditor from "@/components/Workflow/Editor/ReadmeEditor.vue";
import WorkflowAttributes from "@/components/Workflow/Editor/WorkflowAttributes.vue";
import WorkflowGraph from "@/components/Workflow/Editor/WorkflowGraph.vue";

const GET_APP_ROOT_PREFIX = "prefix/" as const;
// Selectors
// `<script setup>` SFCs compile to nameless component objects (their inferred
// name lives on `__name`, which vue-test-utils 1.x doesn't read). Since
// `Index.vue` is itself `<script setup>`, it resolves these children as direct
// object references rather than string tags, so vue-test-utils' `stubs` option
// (which matches by `.name`) can never target them unless we set `.name`
// ourselves on the shared imported component object before mounting.
(ActivityBar as unknown as { name?: string }).name = "ActivityBar";
(WorkflowGraph as unknown as { name?: string }).name = "WorkflowGraph";
(ChangesIndicator as unknown as { name?: string }).name = "ChangesIndicator";

const localVue = getLocalVue();

const mockFlashSavedIndicator = vi.fn();

/**
 * Stub for `ActivityBar`, a component `Index.vue` calls methods on directly
 * (`activityBar.value?.isActiveSideBar/setActiveSideBar`). Renders its
 * `side-panel` slot, passing `isActiveSideBar` as the `is-active-side-bar`
 * scoped slot prop, so `WorkflowAttributes` etc. render underneath it, and
 * tracks the "active" panel reactively so `showAttributes()` can switch it.
 */
const activityBarStub = defineComponent({
    data(): { activeSideBar: string } {
        return { activeSideBar: "workflow-editor-attributes" };
    },
    methods: {
        isActiveSideBar(this: { activeSideBar: string }, name: string) {
            return this.activeSideBar === name;
        },
        setActiveSideBar(this: { activeSideBar: string }, name: string) {
            this.activeSideBar = name;
        },
    },
    template: `<div><slot name="side-panel" :is-active-side-bar="isActiveSideBar" /></div>`,
});

function editorStubs() {
    return {
        ActivityBar: activityBarStub,
        // The real textarea, so the save-as tests go through bootstrap-vue's value/update v-model.
        // An auto-stub wouldn't carry its legacy compatConfig and would take modelValue instead.
        BFormTextarea: false,
        WorkflowGraph: {
            template: "<div />",
            props: ["datatypesMapper"],
            methods: {
                fitWorkflow() {},
                setTransform() {},
            },
        },
        // `Index.vue` calls `changesIndicator.value?.flashSavedIndicator()` directly after a
        // successful save; the default auto-stub doesn't expose it, so `onSave` would throw.
        ChangesIndicator: {
            template: "<div />",
            methods: {
                flashSavedIndicator: mockFlashSavedIndicator,
            },
        },
    };
}

// vue-router mocks
const mockPush = vi.fn();
const mockReplace = vi.fn();
let mockRoute: { query: Record<string, string>; fullPath: string } = { query: {}, fullPath: "/" };
vi.mock("vue-router", async (importOriginal) => {
    const actual = (await importOriginal()) as Record<string, unknown>;
    return {
        ...actual,
        useRouter: () => ({ push: mockPush, replace: mockReplace }),
        useRoute: () => mockRoute,
    };
});

vi.mock("./modules/services");
vi.mock("@/onload/loadConfig");
vi.mock("./modules/utilities");
vi.mock("@/components/Workflow/workflows.services");

const { server, http } = useServerMock();

const mockGetAppRoot = vi.mocked(getAppRoot);
const mockGetStateUpgradeMessages = vi.mocked(getStateUpgradeMessages);
const mockGetFilledDefaults = vi.mocked(getFilledDefaults);
const mockLoadWorkflow = vi.mocked(getWorkflowFull);
const mockGetVersions = vi.mocked(getVersions);
const mockSaveWorkflow = vi.mocked(saveWorkflow);
const mockGetModule = vi.mocked(getModule);

describe("Index", () => {
    beforeEach(() => {
        vi.spyOn(window, "requestAnimationFrame").mockImplementation(() => 0);

        mockPush.mockClear();
        mockReplace.mockClear();
        mockFlashSavedIndicator.mockClear();
        mockRoute = { query: {}, fullPath: "/" };

        // `useMagicKeys` (undo/redo shortcuts) always wraps a `Set` in `reactive()`
        // TODO: Remove this once we upgrade to Vue 3?
        suppressExpectedErrorMessages(["Vue 2 does not support reactive collection types"]);

        // return the structure expected by `fromSimple`
        mockLoadWorkflow.mockResolvedValue({ steps: {}, comments: [], tags: [] });
        mockGetVersions.mockResolvedValue([]);
        mockGetStateUpgradeMessages.mockImplementation(() => []);
        mockGetFilledDefaults.mockImplementation(() => []);
        mockGetAppRoot.mockImplementation(() => GET_APP_ROOT_PREFIX);
        mockUnprivilegedToolsRequest(server, http);
    });

    describe("default mount", () => {
        let wrapper: VueWrapper;
        let stateStore: ReturnType<typeof useWorkflowStateStore>;

        beforeEach(() => {
            const testingPinia = createTestingPinia({ createSpy: vi.fn, stubActions: false });
            setActivePinia(testingPinia);
            const datatypesStore = useDatatypesMapperStore();
            datatypesStore.datatypesMapper = testDatatypesMapper;

            stateStore = useWorkflowStateStore("workflow_id");

            wrapper = shallowMount(Index as object, {
                propsData: {
                    workflowId: "workflow_id",
                    initialVersion: 1,
                    workflowTags: ["moo", "cow"],
                    workflows: [],
                    toolbox: [],
                },
                global: localVue,
                pinia: testingPinia,
                // mock out components that have exposed methods used by Index.vue.
                stubs: editorStubs(),
            });
        });

        async function resetChanges() {
            stateStore.hasChanges = false;
            await nextTick();
        }

        it("resolves datatypes", async () => {
            const workflowGraph = wrapper.findComponent(WorkflowGraph);

            expect(workflowGraph.props("datatypesMapper")).toEqual(testDatatypesMapper);
            expect(workflowGraph.props("datatypesMapper")).not.toBeNull();
            expect(workflowGraph.props("datatypesMapper")).not.toBeUndefined();
        });

        it("does not have changes once the initial load settles", async () => {
            await flushPromises();
            expect(stateStore.hasChanges).toBeFalsy();
        });

        it("assigns a fresh id and uuid when cloning a step, including its workflow_outputs", async () => {
            await flushPromises();

            const stepStore = useWorkflowStepStore("workflow_id");
            const sourceStep = stepStore.addStep({
                type: "tool",
                label: "source label",
                name: "source step",
                content_id: "cat1",
                tool_id: "cat1",
                tool_state: {},
                input_connections: {},
                inputs: [],
                outputs: [],
                position: { left: 0, top: 0 },
                uuid: "11111111-1111-1111-1111-111111111111",
                workflow_outputs: [{ output_name: "out1", uuid: "22222222-2222-2222-2222-222222222222" }],
            });

            wrapper.findComponent(WorkflowGraph).vm.$emit("onClone", String(sourceStep.id));
            await nextTick();

            const clonedStepId = Object.keys(stepStore.steps).find((stepId) => stepId !== String(sourceStep.id))!;
            const clonedStep = stepStore.steps[clonedStepId]!;

            // The clone must not keep the source step's uuid, otherwise saving
            // the workflow fails with "Duplicate step UUID ... in request."
            expect(clonedStep.uuid).not.toBe(sourceStep.uuid);
            expect(clonedStep.label).not.toBe(sourceStep.label);

            // Nor may it keep its workflow_outputs' uuids, otherwise saving fails with
            // "Duplicate workflow output UUID ... in request." instead.
            expect(clonedStep.workflow_outputs?.[0]?.uuid).not.toBe(sourceStep.workflow_outputs?.[0]?.uuid);
        });

        it("routes to download URL and respects Galaxy prefix", async () => {
            Object.defineProperty(window, "location", {
                value: { href: "original" },
                writable: true,
            });

            wrapper.findComponent(activityBarStub).vm.$emit("activityClicked", "workflow-download");
            await flushPromises();

            expect(window.location.href).toBe(
                `${GET_APP_ROOT_PREFIX}api/workflows/workflow_id/download?format=json-download`,
            );
            expect(window.location.href).not.toBe("api/workflows/workflow_id/download?format=json-download");
        });

        it("tracks changes to annotations", async () => {
            expect(stateStore.hasChanges).toBeFalsy();

            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:annotationCurrent", "original annotation");
            await nextTick();
            expect(stateStore.hasChanges).toBeTruthy();

            await resetChanges();

            // Re-emitting the same value should not mark the workflow as changed again.
            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:annotationCurrent", "original annotation");
            await nextTick();
            expect(stateStore.hasChanges).toBeFalsy();

            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:annotationCurrent", "new annotation");
            await nextTick();
            expect(stateStore.hasChanges).toBeTruthy();
        });

        it("tracks changes to name", async () => {
            expect(stateStore.hasChanges).toBeFalsy();

            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:nameCurrent", "original name");
            await nextTick();
            expect(stateStore.hasChanges).toBeTruthy();

            await resetChanges();

            // Re-emitting the same value should not mark the workflow as changed again.
            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:nameCurrent", "original name");
            await nextTick();
            expect(stateStore.hasChanges).toBeFalsy();

            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:nameCurrent", "new name");
            await nextTick();
            expect(stateStore.hasChanges).toBeTruthy();
        });

        it("tracks changes to help", async () => {
            expect(stateStore.hasChanges).toBeFalsy();

            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:helpCurrent", "original help");
            await nextTick();
            expect(stateStore.hasChanges).toBeTruthy();

            await resetChanges();

            // Re-emitting the same value should not mark the workflow as changed again.
            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:helpCurrent", "original help");
            await nextTick();
            expect(stateStore.hasChanges).toBeFalsy();

            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:helpCurrent", "new help");
            await nextTick();
            expect(stateStore.hasChanges).toBeTruthy();
        });

        it("tracks changes to logoUrl", async () => {
            expect(stateStore.hasChanges).toBeFalsy();

            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:logoUrlCurrent", "http://example.com/a.png");
            await nextTick();
            expect(stateStore.hasChanges).toBeTruthy();

            await resetChanges();

            // Re-emitting the same value should not mark the workflow as changed again.
            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:logoUrlCurrent", "http://example.com/a.png");
            await nextTick();
            expect(stateStore.hasChanges).toBeFalsy();

            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:logoUrlCurrent", "http://example.com/b.png");
            await nextTick();
            expect(stateStore.hasChanges).toBeTruthy();
        });

        it("tracks changes to readme", async () => {
            // wait for the initial workflow load to settle before making changes.
            await flushPromises();
            expect(stateStore.hasChanges).toBeFalsy();

            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:readme-active", true);
            await nextTick();

            wrapper.findComponent(ReadmeEditor).vm.$emit("update:readmeCurrent", "original readme");
            await nextTick();
            expect(stateStore.hasChanges).toBeTruthy();

            await resetChanges();

            // Re-emitting the same value should not mark the workflow as changed again.
            wrapper.findComponent(ReadmeEditor).vm.$emit("update:readmeCurrent", "original readme");
            await nextTick();
            expect(stateStore.hasChanges).toBeFalsy();

            wrapper.findComponent(ReadmeEditor).vm.$emit("update:readmeCurrent", "new readme");
            await nextTick();
            expect(stateStore.hasChanges).toBeTruthy();
        });

        it("closes the readme editor when leaving the attributes activity, but not for undo-redo", async () => {
            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:readme-active", true);
            await nextTick();
            expect(wrapper.findComponent(ReadmeEditor).exists()).toBe(true);

            // Switching to the undo-redo activity is the one exception: readme stays open.
            wrapper.findComponent(activityBarStub).vm.setActiveSideBar("workflow-undo-redo");
            await nextTick();
            expect(wrapper.findComponent(ReadmeEditor).exists()).toBe(true);

            // Any other activity closes the readme editor.
            wrapper.findComponent(activityBarStub).vm.setActiveSideBar("workflow-editor-tools");
            await nextTick();
            expect(wrapper.findComponent(ReadmeEditor).exists()).toBe(false);
        });

        it("clears hasChanges after a successful save", async () => {
            mockSaveWorkflow.mockResolvedValue({ version: 1 });

            // wait for the initial workflow load to settle before making changes.
            await flushPromises();

            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:annotationCurrent", "a change");
            await nextTick();
            expect(stateStore.hasChanges).toBeTruthy();

            wrapper.findComponent<typeof GButton>("#workflow-save-button").vm.$emit("click");
            await flushPromises();

            expect(mockSaveWorkflow).toHaveBeenCalled();
            expect(stateStore.hasChanges).toBeFalsy();
            expect(mockFlashSavedIndicator).toHaveBeenCalledOnce();
        });

        it("keeps edits made during a save dirty and does not show saved feedback", async () => {
            let resolveSave: (value: { version: number }) => void = () => {};
            mockSaveWorkflow.mockImplementation(
                () =>
                    new Promise<{ version: number }>((resolve) => {
                        resolveSave = resolve;
                    }),
            );
            await flushPromises();

            const workflowAttributes = wrapper.findComponent(WorkflowAttributes);
            workflowAttributes.vm.$emit("update:annotationCurrent", "submitted annotation");
            await nextTick();

            wrapper.findComponent<typeof GButton>("#workflow-save-button").vm.$emit("click");
            await nextTick();
            wrapper.findComponent(WorkflowAttributes).vm.$emit("update:annotationCurrent", "newer annotation");
            await nextTick();
            resolveSave({ version: 2 });
            await flushPromises();

            expect(mockSaveWorkflow).toHaveBeenCalledWith(
                expect.objectContaining({ annotation: "submitted annotation" }),
            );
            expect(wrapper.findComponent(WorkflowAttributes).props("annotation")).toBe("newer annotation");
            expect(stateStore.hasChanges).toBeTruthy();
            expect(mockFlashSavedIndicator).not.toHaveBeenCalled();
        });

        it("save as calls createWorkflow with the provided name and annotation", async () => {
            const createWorkflowSpy = vi
                .spyOn(Services.prototype, "createWorkflow")
                .mockResolvedValue({ id: "new_id", name: "My New Workflow", number_of_steps: 3 });
            mockSaveWorkflow.mockResolvedValue({ version: 1 });

            wrapper.findComponent(GFormInput).vm.$emit("update:modelValue", "My New Workflow");
            await wrapper.findComponent(BFormTextarea).find("textarea").setValue("A description");
            await nextTick();

            wrapper.findComponent<typeof GModal>("[data-description='save-as-modal']").vm.$emit("ok");
            await flushPromises();

            expect(createWorkflowSpy).toHaveBeenCalledWith(
                expect.objectContaining({ name: "My New Workflow", annotation: "A description" }),
            );
            // Rule out the "no name provided" fallback naming, so this is actually
            // checking that the typed-in name was used, not just any call at all.
            expect(createWorkflowSpy).not.toHaveBeenCalledWith(
                expect.objectContaining({ name: expect.stringContaining("SavedAs_") }),
            );
        });

        it("save-as field values are intact when doSaveAs runs (not cleared by close event)", async () => {
            const createWorkflowSpy = vi
                .spyOn(Services.prototype, "createWorkflow")
                .mockResolvedValue({ id: "new_id", name: "My New Workflow", number_of_steps: 1 });
            mockSaveWorkflow.mockResolvedValue({ version: 1 });

            wrapper.findComponent(GFormInput).vm.$emit("update:modelValue", "My New Workflow");
            await nextTick();

            wrapper.findComponent<typeof GModal>("[data-description='save-as-modal']").vm.$emit("ok");
            await flushPromises();

            // if fields were cleared before doSaveAs ran, name would be the "SavedAs_..." fallback
            expect(createWorkflowSpy).toHaveBeenCalledWith(expect.objectContaining({ name: "My New Workflow" }));
        });

        it("resets save-as fields when the modal is cancelled", async () => {
            wrapper.findComponent(GFormInput).vm.$emit("update:modelValue", "My New Workflow");
            await wrapper.findComponent(BFormTextarea).find("textarea").setValue("A description");

            expect(wrapper.findComponent(GFormInput).props("modelValue")).toBe("My New Workflow");

            wrapper.findComponent<typeof GModal>("[data-description='save-as-modal']").vm.$emit("cancel");
            await nextTick();

            expect(wrapper.findComponent(GFormInput).props("modelValue")).toBeNull();
            expect(wrapper.findComponent(BFormTextarea).find("textarea").element.value).toBe("");
        });

        it("prevents navigation only if hasChanges", async () => {
            expect(stateStore.hasChanges).toBeFalsy();

            const workflowAttributes = wrapper.findComponent(WorkflowAttributes);
            expect(workflowAttributes.exists()).toBe(true);
            workflowAttributes.vm.$emit("update:nameCurrent", "trigger change");
            await nextTick();

            expect(stateStore.hasChanges).toBeTruthy();
            await nextTick();

            const confirmationRequired = emittedArg(wrapper, "update:confirmation");
            expect(confirmationRequired).toBeTruthy();
        });

        describe("Messages modal", () => {
            it("shows an error when clicking Save fails, and clears it once the modal is dismissed", async () => {
                mockSaveWorkflow.mockRejectedValue(new Error("Test error message"));

                // wait for workflow to load
                await flushPromises();

                // save button is disabled initially until a change is made
                expect(wrapper.findComponent<typeof GButton>("#workflow-save-button").props("disabled")).toBe(true);

                // simulate WorkflowGraph making a change to enable the Save button
                wrapper.findComponent(WorkflowGraph).vm.$emit("onChange");
                await nextTick();

                // save button is now enabled
                expect(wrapper.findComponent<typeof GButton>("#workflow-save-button").props("disabled")).toBe(false);

                wrapper.findComponent<typeof GButton>("#workflow-save-button").vm.$emit("click");
                await flushPromises();

                const modal = wrapper.findComponent<typeof GModal>("[data-description='workflow editor error modal']");
                expect(modal.props("show")).toBe(true);
                expect(modal.props("title")).toBe("Saving workflow failed...");
                expect(modal.findComponent(GAlert).props("variant")).toBe("danger");
                // Rule out a stale/leftover title from a previous state, so this is
                // actually checking the error from *this* failed save.
                expect(modal.props("title")).not.toBe("Workflow Editor Error");
                expect(mockFlashSavedIndicator).not.toHaveBeenCalled();

                // dismissing the modal (as a user closing it would) should clear the message
                modal.vm.$emit("close");
                await nextTick();

                expect(
                    wrapper
                        .findComponent<typeof GModal>("[data-description='workflow editor error modal']")
                        .props("show"),
                ).toBe(false);
            });
        });
    });

    describe("module updates from the node inspector", () => {
        let stepStore: ReturnType<typeof useWorkflowStepStore>;
        let stateStore: ReturnType<typeof useWorkflowStateStore>;

        function moduleData(toolState: object) {
            return {
                content_id: "cat1",
                inputs: [],
                outputs: [],
                config_form: { inputs: [] },
                tool_state: toolState,
                tool_version: "1.0",
                errors: null,
            };
        }

        async function mountWithSteps(stepCount: number) {
            const testingPinia = createTestingPinia({ createSpy: vi.fn, stubActions: false });
            setActivePinia(testingPinia);
            useDatatypesMapperStore().datatypesMapper = testDatatypesMapper;
            stateStore = useWorkflowStateStore("workflow_id");
            stepStore = useWorkflowStepStore("workflow_id");
            const stubs = editorStubs();
            const wrapper = shallowMount(Index as object, {
                propsData: { workflowId: "workflow_id", initialVersion: 1, workflows: [], toolbox: [] },
                localVue,
                pinia: testingPinia,
                // render the graph's slot so the node inspector mounts for the active step
                stubs: { ...stubs, WorkflowGraph: { ...stubs.WorkflowGraph, template: "<div><slot /></div>" } },
            });
            await flushPromises();
            const stepIds = [];
            for (let i = 0; i < stepCount; i++) {
                const step = stepStore.addStep({
                    type: "tool",
                    label: `step ${i}`,
                    name: `step ${i}`,
                    content_id: "cat1",
                    tool_id: "cat1",
                    tool_state: {},
                    input_connections: {},
                    inputs: [],
                    outputs: [],
                    position: { left: 0, top: 0 },
                    workflow_outputs: [],
                });
                stepIds.push(step.id);
            }
            stateStore.activeNodeId = stepIds[0] ?? null;
            await nextTick();
            return { wrapper, stepIds };
        }

        function emitDataChanged(wrapper: VueWrapper, stepId: number, data: object) {
            wrapper.findComponent(NodeInspector).vm.$emit("dataChanged", stepId, data);
        }

        function refactoredWorkflow(label: string, version: number) {
            const step = {
                id: 0,
                type: "tool",
                label,
                name: label,
                content_id: "cat1",
                tool_id: "cat1",
                tool_state: {},
                input_connections: {},
                inputs: [],
                outputs: [],
                position: { left: 0, top: 0 },
                workflow_outputs: [],
            };
            return { name: label, annotation: "", tags: [], version, comments: [], steps: { 0: step } };
        }

        function stepLabels() {
            return Object.values(stepStore.steps).map((step) => step.label);
        }

        async function refactorTo(wrapper: VueWrapper, label: string, version: number) {
            wrapper
                .findComponent(RefactorConfirmationModal)
                .vm.$emit("onRefactor", { workflow: refactoredWorkflow(label, version) });
            await flushPromises();
        }

        it("asks to upgrade every sub-workflow step recursively", async () => {
            const nested = refactoredWorkflow("nested", 0);
            mockLoadWorkflow.mockResolvedValue({
                ...nested,
                steps: { 0: { ...nested.steps[0], type: "subworkflow", tool_id: null, content_id: "nested_workflow" } },
            });
            const { wrapper } = await mountWithSteps(0);
            wrapper.findComponent(activityBarStub).vm.$emit("activityClicked", "workflow-upgrade-subworkflows");
            await flushPromises();
            expect(wrapper.findComponent(RefactorConfirmationModal).props("refactorActions")).toEqual([
                { action_type: "upgrade_subworkflow", step: { order_index: 0 }, recursive: true },
            ]);
        });

        it("undoes and redoes refactors as unsaved changes, without losing the newest version", async () => {
            const { wrapper } = await mountWithSteps(2);
            const undoRedoStore = useUndoRedoStore("workflow_id");
            await refactorTo(wrapper, "first refactor", 2);
            expect(stepLabels()).toEqual(["first refactor"]);
            expect(stateStore.hasChanges).toBe(false);
            expect(undoRedoStore.undoStackLength).toBe(1);
            await refactorTo(wrapper, "second refactor", 3);
            expect(undoRedoStore.undoStackLength).toBe(2);

            undoRedoStore.undo();
            await nextTick();
            expect(stepLabels()).toEqual(["first refactor"]);
            expect(stateStore.hasChanges).toBe(true);
            expect(wrapper.findComponent(WorkflowGraph).exists()).toBe(true);

            undoRedoStore.undo();
            await nextTick();
            expect(stepLabels()).toEqual(["step 0", "step 1"]);

            undoRedoStore.redo();
            undoRedoStore.redo();
            await nextTick();
            expect(stepLabels()).toEqual(["second refactor"]);
        });

        it("keeps tags set after a refactor when undoing it", async () => {
            const { wrapper } = await mountWithSteps(1);
            const undoRedoStore = useUndoRedoStore("workflow_id");
            await refactorTo(wrapper, "refactored", 2);
            wrapper.findComponent(WorkflowAttributes).vm.$emit("tags", ["kept"]);

            undoRedoStore.undo();
            await nextTick();
            expect(stepLabels()).toEqual(["step 0"]);
            expect(wrapper.findComponent(WorkflowAttributes).props("tags")).toEqual(["kept"]);
        });

        it("replays edits made after a refactor when rolling the history over it", async () => {
            const { wrapper } = await mountWithSteps(1);
            const undoRedoStore = useUndoRedoStore("workflow_id");
            await refactorTo(wrapper, "refactored", 2);
            const refactor = undoRedoStore.nextUndoAction!;
            const setLabel = (label: string) => stepStore.updateStep({ ...stepStore.getStep(0)!, label });
            undoRedoStore
                .action()
                .onRun(() => setLabel("edited"))
                .onUndo(() => setLabel("refactored"))
                .apply();

            undoRedoStore.rollBackTo(refactor);
            expect(stepLabels()).toEqual(["step 0"]);

            const edit = undoRedoStore.redoActionStack[0]!;
            undoRedoStore.rollForwardTo(edit);
            expect(stepLabels()).toEqual(["edited"]);
        });

        it("skips superseded form edits and applies the latest module response", async () => {
            const { wrapper, stepIds } = await mountWithSteps(1);
            const stepId = stepIds[0]!;
            vi.useFakeTimers();
            try {
                let resolveFirst!: (data: object) => void;
                const firstResponse = new Promise((resolve) => {
                    resolveFirst = resolve;
                });
                mockGetModule.mockReset();
                mockGetModule.mockReturnValueOnce(firstResponse).mockResolvedValueOnce(moduleData({ text: "latest" }));

                emitDataChanged(wrapper, stepId, { text: "first" });
                emitDataChanged(wrapper, stepId, { text: "intermediate" });
                emitDataChanged(wrapper, stepId, { text: "latest" });
                await flushPromises();
                expect(mockGetModule).toHaveBeenCalledTimes(1);

                resolveFirst(moduleData({ text: "first" }));
                await flushPromises();
                expect(stepStore.getStep(stepId)?.tool_state).toEqual({ text: "first" });

                await vi.advanceTimersByTimeAsync(1000);
                await flushPromises();

                expect(mockGetModule).toHaveBeenCalledTimes(2);
                expect(mockGetModule).toHaveBeenLastCalledWith(
                    { text: "latest", input_connections: {} },
                    stepId,
                    stateStore.setLoadingState,
                );
                expect(stepStore.getStep(stepId)?.tool_state).toEqual({ text: "latest" });
            } finally {
                vi.useRealTimers();
            }
        });

        it("applies queued form edits for different steps", async () => {
            const { wrapper, stepIds } = await mountWithSteps(2);
            const [stepZero, stepOne] = stepIds as [number, number];
            vi.useFakeTimers();
            try {
                let resolveFirst!: (data: object) => void;
                const firstResponse = new Promise((resolve) => {
                    resolveFirst = resolve;
                });
                const firstEdit = { text: "first" };
                mockGetModule.mockReset();
                mockGetModule.mockImplementation(({ text }) =>
                    text === firstEdit.text ? firstResponse : Promise.resolve(moduleData({ text })),
                );

                emitDataChanged(wrapper, stepOne, firstEdit);
                emitDataChanged(wrapper, stepZero, { text: "step 0" });
                emitDataChanged(wrapper, stepOne, { text: "step 1" });

                resolveFirst(moduleData(firstEdit));
                await flushPromises();
                await vi.advanceTimersByTimeAsync(1000);
                await flushPromises();

                expect(mockGetModule).toHaveBeenCalledWith(
                    { text: "step 0", input_connections: {} },
                    stepZero,
                    stateStore.setLoadingState,
                );
                expect(stepStore.getStep(stepZero)?.tool_state).toEqual({ text: "step 0" });
                expect(stepStore.getStep(stepOne)?.tool_state).toEqual({ text: "step 1" });
            } finally {
                vi.useRealTimers();
            }
        });

        describe("outputs that depend on a step's connections", () => {
            const toolForm = { id: "cat1", version: "1.0", uuid: undefined, inputs: [] };
            const connectedOutputs = [{ name: "out_1" }, { name: "out_2" }];
            const unconnectedOutputs = [{ name: "out_1" }];

            function connection(inputStepId: number, outputStepId: number) {
                return {
                    input: { stepId: inputStepId, name: "input_2", connectorType: "input" as const },
                    output: { stepId: outputStepId, name: "out_1", connectorType: "output" as const },
                };
            }

            /** Mounts a source step, a target whose outputs depend on its connections, and `others` more steps. */
            async function mountConnectable(others = 0) {
                const { wrapper, stepIds } = await mountWithSteps(2 + others);
                const [source, target, ...otherSteps] = stepIds as [number, number, ...number[]];
                stepStore.updateStep({
                    ...stepStore.getStep(target)!,
                    config_form: toolForm,
                    tool_state: { input_2: { __class__: "RuntimeValue" } },
                    outputs: unconnectedOutputs as never,
                    outputs_depend_on_connections: true,
                });
                await nextTick();
                mockGetModule.mockReset();
                mockGetModule.mockImplementation(async (requestData) => ({
                    ...moduleData({}),
                    outputs: Object.values(requestData.input_connections ?? {}).some((links) =>
                        Array.isArray(links) ? links.length : links,
                    )
                        ? connectedOutputs
                        : unconnectedOutputs,
                }));
                return { wrapper, source, target, otherSteps };
            }

            it("keeps the workflow output of an output a refresh hides when it applies a queued form edit", async () => {
                vi.useFakeTimers();
                try {
                    const { wrapper, source, target } = await mountConnectable();
                    const connectionStore = useConnectionStore("workflow_id");
                    connectionStore.addConnection(connection(target, source));
                    await flushPromises();
                    const workflowOutput = { output_name: "out_2", label: "labelled out_2" };
                    stepStore.updateStep({ ...stepStore.getStep(target)!, workflow_outputs: [workflowOutput] });
                    let resolveFirst!: (data: object) => void;
                    mockGetModule.mockReturnValueOnce(new Promise((resolve) => (resolveFirst = resolve)));

                    emitDataChanged(wrapper, target, { text: "first" });
                    emitDataChanged(wrapper, target, { text: "second" });
                    // the refresh replaces the queued second edit, and applies it
                    connectionStore.removeConnection(getConnectionId(connection(target, source)));
                    await flushPromises();
                    resolveFirst({ ...moduleData({ text: "first" }), outputs: connectedOutputs });
                    await vi.advanceTimersByTimeAsync(1000);
                    await flushPromises();

                    expect(mockGetModule.mock.lastCall?.[0]).toMatchObject({ text: "second", input_connections: {} });
                    expect(stepStore.getStep(target)?.outputs).toEqual(unconnectedOutputs);
                    expect(stepStore.getStep(target)?.workflow_outputs).toEqual([workflowOutput]);

                    // undoing the edit brings its output back, with the workflow output
                    useUndoRedoStore("workflow_id").undo();
                    expect(stepStore.getStep(target)?.outputs).toEqual(connectedOutputs);
                    expect(stepStore.getStep(target)?.workflow_outputs).toEqual([workflowOutput]);
                } finally {
                    vi.useRealTimers();
                }
            });

            it("keeps the workflow output of an output a refresh hides", async () => {
                vi.useFakeTimers();
                try {
                    const { source, target } = await mountConnectable();
                    const connectionStore = useConnectionStore("workflow_id");
                    connectionStore.addConnection(connection(target, source));
                    await flushPromises();
                    const workflowOutput = { output_name: "out_2", label: "labelled out_2" };
                    stepStore.updateStep({ ...stepStore.getStep(target)!, workflow_outputs: [workflowOutput] });

                    connectionStore.removeConnection(getConnectionId(connection(target, source)));
                    await vi.advanceTimersByTimeAsync(1000);
                    await flushPromises();
                    expect(stepStore.getStep(target)?.outputs).toEqual(unconnectedOutputs);
                    expect(stepStore.getStep(target)?.workflow_outputs).toEqual([workflowOutput]);

                    connectionStore.addConnection(connection(target, source));
                    await vi.advanceTimersByTimeAsync(1000);
                    await flushPromises();
                    expect(stepStore.getStep(target)?.outputs).toEqual(connectedOutputs);
                    expect(stepStore.getStep(target)?.workflow_outputs).toEqual([workflowOutput]);
                } finally {
                    vi.useRealTimers();
                }
            });

            it("refreshes the outputs of a duplicated step, which loses links from outside the selection", async () => {
                const { source, target } = await mountConnectable();
                useConnectionStore("workflow_id").addConnection(connection(target, source));
                await flushPromises();
                expect(stepStore.getStep(target)?.outputs).toEqual(connectedOutputs);
                mockGetModule.mockClear();

                stateStore.setStepMultiSelected(target, true);
                useUndoRedoStore("workflow_id").applyAction(new DuplicateSelectionAction("workflow_id"));
                await flushPromises();

                const copy = Object.values(stepStore.steps).find((step) => ![source, target].includes(step.id))!;
                expect(copy.input_connections.input_2 ?? []).toEqual([]);
                expect(mockGetModule).toHaveBeenCalledTimes(1);
                expect(mockGetModule.mock.lastCall?.[0]).toMatchObject({
                    refresh_outputs: true,
                    input_connections: copy.input_connections,
                });
                expect(mockGetModule.mock.lastCall?.[1]).toBe(copy.id);
                expect(stepStore.getStep(copy.id)?.outputs).toEqual(unconnectedOutputs);
                expect(stepStore.getStep(target)?.outputs).toEqual(connectedOutputs);
            });

            it("doesn't refresh a step inserted from the tool panel, whose module has no connections", async () => {
                const { wrapper } = await mountConnectable();
                mockGetModule.mockResolvedValue({
                    ...moduleData({}),
                    outputs: unconnectedOutputs,
                    outputs_depend_on_connections: true,
                });

                wrapper.findComponent(WorkflowGraph).vm.$emit("onCreate", "cat1", "cat1");
                await flushPromises();

                expect(mockGetModule).toHaveBeenCalledTimes(1);
                expect(mockGetModule.mock.lastCall?.[0]).toMatchObject({ input_connections: {} });
                expect(mockGetModule.mock.lastCall?.[0]).not.toHaveProperty("refresh_outputs");
                const inserted = Object.values(stepStore.steps).find((step) => step.name === "cat1")!;
                expect(inserted.outputs_depend_on_connections).toBe(true);
            });

            it("sends the step's connections with form edits", async () => {
                const { wrapper, source, target } = await mountConnectable();
                useConnectionStore("workflow_id").addConnection(connection(target, source));
                await flushPromises();
                mockGetModule.mockClear();

                emitDataChanged(wrapper, target, { text: "edit" });
                await flushPromises();

                expect(mockGetModule).toHaveBeenCalledWith(
                    { text: "edit", input_connections: { input_2: [{ id: source, output_name: "out_1" }] } },
                    target,
                    stateStore.setLoadingState,
                );
            });

            it("refreshes a tool step's outputs when a connection to it is added or removed", async () => {
                vi.useFakeTimers();
                try {
                    const { source, target } = await mountConnectable();
                    const undoRedoStore = useUndoRedoStore("workflow_id");
                    const connectionStore = useConnectionStore("workflow_id");
                    const undoStackLength = undoRedoStore.undoStackLength;

                    undoRedoStore
                        .action()
                        .onRun(() => connectionStore.addConnection(connection(target, source)))
                        .onUndo(() => connectionStore.removeConnection(getConnectionId(connection(target, source))))
                        .apply();
                    await flushPromises();

                    expect(mockGetModule).toHaveBeenCalledTimes(1);
                    expect(mockGetModule).toHaveBeenCalledWith(
                        {
                            type: "tool",
                            refresh_outputs: true,
                            tool_id: "cat1",
                            tool_uuid: undefined,
                            tool_version: "1.0",
                            tool_state: { input_2: { __class__: "RuntimeValue" } },
                            post_job_actions: {},
                            input_connections: { input_2: [{ id: source, output_name: "out_1" }] },
                        },
                        target,
                        stateStore.setLoadingState,
                    );
                    expect(stepStore.getStep(target)?.outputs).toEqual(connectedOutputs);
                    // the refresh itself isn't an undoable action
                    expect(undoRedoStore.undoStackLength).toBe(undoStackLength + 1);

                    undoRedoStore.undo();
                    await vi.advanceTimersByTimeAsync(1000);
                    await flushPromises();

                    expect(mockGetModule).toHaveBeenCalledTimes(2);
                    expect(mockGetModule.mock.lastCall?.[0]).toMatchObject({ input_connections: {} });
                    expect(stepStore.getStep(target)?.outputs).toEqual(unconnectedOutputs);
                    expect(undoRedoStore.hasRedo).toBe(true);
                } finally {
                    vi.useRealTimers();
                }
            });

            it("applies a queued form edit that a refresh replaces", async () => {
                vi.useFakeTimers();
                try {
                    const { wrapper, source, target } = await mountConnectable();
                    let resolveFirst!: (data: object) => void;
                    mockGetModule.mockReturnValueOnce(new Promise((resolve) => (resolveFirst = resolve)));

                    emitDataChanged(wrapper, target, { text: "first" });
                    emitDataChanged(wrapper, target, { text: "latest" });
                    useConnectionStore("workflow_id").addConnection(connection(target, source));
                    await flushPromises();
                    resolveFirst(moduleData({ text: "first" }));
                    await vi.advanceTimersByTimeAsync(1000);
                    await flushPromises();

                    expect(mockGetModule).toHaveBeenCalledTimes(2);
                    expect(mockGetModule.mock.lastCall?.[0]).toEqual({
                        text: "latest",
                        input_connections: { input_2: [{ id: source, output_name: "out_1" }] },
                    });
                    expect(stepStore.getStep(target)?.outputs).toEqual(connectedOutputs);
                } finally {
                    vi.useRealTimers();
                }
            });

            it.each([
                ["whose outputs don't depend on its connections", { outputs_depend_on_connections: false }],
                ["whose tool isn't loaded", { config_form: undefined }],
            ])("refreshes a connected step but not one %s", async (_description, partialStep) => {
                const { source, target, otherSteps } = await mountConnectable(1);
                const other = otherSteps[0]!;
                stepStore.updateStep({
                    ...stepStore.getStep(other)!,
                    config_form: toolForm,
                    outputs_depend_on_connections: true,
                    ...partialStep,
                });
                await nextTick();

                const connectionStore = useConnectionStore("workflow_id");
                connectionStore.addConnection(connection(other, source));
                connectionStore.addConnection(connection(target, source));
                await flushPromises();

                expect(mockGetModule).toHaveBeenCalledTimes(1);
                expect(mockGetModule.mock.lastCall?.[1]).toBe(target);
            });

            /** A source step and a connected target whose outputs depend on its connections, as the server sends them. */
            function serverSteps(firstId: number) {
                const step = {
                    type: "tool",
                    content_id: "cat1",
                    tool_id: "cat1",
                    tool_state: {},
                    inputs: [],
                    position: { left: 0, top: 0 },
                    workflow_outputs: [],
                };
                return {
                    [firstId]: {
                        ...step,
                        id: firstId,
                        label: "source",
                        input_connections: {},
                        outputs: [{ name: "out_1" }],
                    },
                    [firstId + 1]: {
                        ...step,
                        id: firstId + 1,
                        label: "target",
                        config_form: toolForm,
                        input_connections: { input_2: [{ id: firstId, output_name: "out_1" }] },
                        outputs: connectedOutputs,
                        outputs_depend_on_connections: true,
                    },
                };
            }

            it("doesn't refresh the steps of a refactored workflow, whose outputs the server computed", async () => {
                const { wrapper } = await mountConnectable();
                const workflow = { name: "refactored", annotation: "", tags: [], version: 2, comments: [] };

                wrapper
                    .findComponent(RefactorConfirmationModal)
                    .vm.$emit("onRefactor", { workflow: { ...workflow, steps: serverSteps(0) } });
                await flushPromises();

                expect(stepStore.getStep(1)?.label).toBe("target");
                expect(mockGetModule).not.toHaveBeenCalled();
            });

            it("doesn't refresh steps copied from another workflow, which keep their connections", async () => {
                const { wrapper } = await mountConnectable();
                mockLoadWorkflow.mockResolvedValue({ name: "copied", steps: serverSteps(0), comments: [], tags: [] });

                wrapper.findComponent(activityBarStub).vm.setActiveSideBar("workflow-editor-workflows");
                await nextTick();
                wrapper.findComponent(WorkflowPanel).vm.$emit("insertWorkflowSteps", "other_workflow", 2);
                await flushPromises();

                expect(Object.values(stepStore.steps).filter((step) => step.label === "target")).toHaveLength(1);
                expect(mockGetModule).not.toHaveBeenCalled();
            });

            it("refreshes again if the step changes while its outputs are computed", async () => {
                vi.useFakeTimers();
                try {
                    const { source, target } = await mountConnectable();
                    let resolveFirst!: (data: object) => void;
                    mockGetModule.mockReturnValueOnce(new Promise((resolve) => (resolveFirst = resolve)));

                    useConnectionStore("workflow_id").addConnection(connection(target, source));
                    await flushPromises();
                    expect(mockGetModule).toHaveBeenCalledTimes(1);
                    // e.g. undo of a form edit, which restores the step outside the queue
                    stepStore.updateStep({ ...stepStore.getStep(target)!, tool_state: { text: "undone" } });
                    resolveFirst({ outputs: [{ name: "stale" }] });
                    await vi.advanceTimersByTimeAsync(1000);
                    await flushPromises();

                    expect(mockGetModule).toHaveBeenCalledTimes(2);
                    expect(mockGetModule.mock.lastCall?.[0]).toMatchObject({ tool_state: { text: "undone" } });
                    expect(stepStore.getStep(target)?.outputs).toEqual(connectedOutputs);
                } finally {
                    vi.useRealTimers();
                }
            });
        });
    });

    describe("while the workflow loads", () => {
        let stateStore: ReturnType<typeof useWorkflowStateStore>;
        let resolveVersions: (versions: never[]) => void;

        /** Mounts the editor and lets loading run up to the (held) versions request. */
        async function mountWithPendingVersions() {
            mockLoadWorkflow.mockResolvedValue({
                name: "loaded name",
                annotation: "loaded annotation",
                steps: {},
                comments: [],
                tags: [],
            });
            mockGetVersions.mockReturnValue(new Promise((resolve) => (resolveVersions = resolve)));

            const testingPinia = createTestingPinia({ createSpy: vi.fn, stubActions: false });
            setActivePinia(testingPinia);
            useDatatypesMapperStore().datatypesMapper = testDatatypesMapper;
            stateStore = useWorkflowStateStore("workflow_id");
            const wrapper = shallowMount(Index as object, {
                propsData: { workflowId: "workflow_id", initialVersion: 1, workflows: [], toolbox: [] },
                global: localVue,
                pinia: testingPinia,
                stubs: editorStubs(),
            });
            await flushPromises();
            expect(wrapper.findComponent(WorkflowAttributes).props("name")).toBe("loaded name");
            return wrapper;
        }

        it("does not mark loaded attributes as unsaved changes", async () => {
            const wrapper = await mountWithPendingVersions();

            expect(stateStore.hasChanges).toBe(false);
            wrapper.findComponent(activityBarStub).vm.$emit("activityClicked", "exit");
            await flushPromises();
            expect(wrapper.findComponent(SaveChangesModal).props("showModal")).toBe(false);
            expect(mockPush).toHaveBeenCalledWith("/workflows/list");

            resolveVersions([]);
            await flushPromises();
            expect(stateStore.hasChanges).toBe(false);
        });

        it("keeps a workflow upgraded on load marked as changed", async () => {
            mockGetStateUpgradeMessages.mockImplementation(() => [
                { stepIndex: "0", name: "cat1", details: ["upgraded"], iconType: "tool", label: "" },
            ]);
            await mountWithPendingVersions();

            expect(stateStore.hasChanges).toBe(true);

            resolveVersions([]);
            await flushPromises();
            expect(stateStore.hasChanges).toBe(true);
        });

        it("shows filled defaults once loading settles, so accepting them isn't reset", async () => {
            const filled = [{ stepIndex: "0", name: "cat1", details: ["filled"], iconType: "tool", label: "" }];
            mockGetFilledDefaults.mockImplementation(() => filled);
            const wrapper = await mountWithPendingVersions();
            const modal = wrapper.findComponent(StateUpgradeModal);
            expect(modal.props("filledDefaults")).toEqual([]);

            resolveVersions([]);
            await flushPromises();
            expect(modal.props("filledDefaults")).toEqual(filled);
            expect(stateStore.hasChanges).toBe(false);

            modal.vm.$emit("accept");
            await flushPromises();
            expect(stateStore.hasChanges).toBe(true);
        });

        it("passes issues and filled defaults to the modal together, so it opens once", async () => {
            const issues = [{ stepIndex: "0", name: "cat1", details: ["upgraded"], iconType: "tool", label: "" }];
            const filled = [{ stepIndex: "0", name: "cat1", details: ["filled"], iconType: "tool", label: "" }];
            mockGetStateUpgradeMessages.mockImplementation(() => issues);
            mockGetFilledDefaults.mockImplementation(() => filled);
            const wrapper = await mountWithPendingVersions();
            const modal = wrapper.findComponent(StateUpgradeModal);
            expect(modal.props("stateMessages")).toEqual([]);
            expect(modal.props("filledDefaults")).toEqual([]);

            resolveVersions([]);
            await flushPromises();
            expect(modal.props("stateMessages")).toEqual(issues);
            expect(modal.props("filledDefaults")).toEqual(filled);
        });
    });

    describe("onNavigate", () => {
        let stateStore: ReturnType<typeof useWorkflowStateStore>;

        /** Mounts a fresh Index instance, so route state (and router.push call
         * history) never leaks between these tests. */
        async function mountForNav(propsData: Record<string, unknown> = {}) {
            const testingPinia = createTestingPinia({ createSpy: vi.fn, stubActions: false });
            setActivePinia(testingPinia);
            const datatypesStore = useDatatypesMapperStore();
            datatypesStore.datatypesMapper = testDatatypesMapper;

            const w = shallowMount(Index as object, {
                propsData: {
                    workflowId: "workflow_id",
                    initialVersion: 1,
                    workflowTags: [],
                    workflows: [],
                    toolbox: [],
                    ...propsData,
                },
                global: localVue,
                pinia: testingPinia,
                stubs: editorStubs(),
            });
            await flushPromises();

            // When `workflowId` is omitted (new temp workflow), `Index.vue` scopes
            // its stores to a randomly generated uid, not "workflow_id" — read the
            // actual id `WorkflowAttributes` was given rather than guessing it.
            const resolvedId = w.findComponent(WorkflowAttributes).props("id") as string;
            stateStore = useWorkflowStateStore(resolvedId);

            return w;
        }

        /** Marks the workflow as changed via a real user-facing event (annotation
         * update through `WorkflowAttributes`), rather than reaching into internals. */
        async function triggerHasChanges(w: VueWrapper) {
            w.findComponent(WorkflowAttributes).vm.$emit("update:annotationCurrent", "trigger change");
            await nextTick();
            expect(stateStore.hasChanges).toBeTruthy();
        }

        /** `Index.vue` never exposes `onNavigate` directly; the "exit" activity
         * routes to "/workflows/list" through it with no forceSave/appendVersion,
         * matching what these tests exercise. */
        async function triggerOnNavigateToList(w: VueWrapper) {
            w.findComponent(activityBarStub).vm.$emit("activityClicked", "exit");
        }

        beforeEach(() => {
            mockSaveWorkflow.mockReset();
            mockSaveWorkflow.mockResolvedValue({ version: 1 });
        });

        it("navigates immediately when there are no unsaved changes", async () => {
            const wrapper = await mountForNav();

            await triggerOnNavigateToList(wrapper);
            await flushPromises();

            expect(wrapper.findComponent(SaveChangesModal).props("showModal")).toBe(false);
            expect(mockSaveWorkflow).not.toHaveBeenCalled();
            expect(mockPush).toHaveBeenCalledWith("/workflows/list");
        });

        it("shows the save-changes modal instead of navigating when there are unsaved changes", async () => {
            const wrapper = await mountForNav();
            await triggerHasChanges(wrapper);

            await triggerOnNavigateToList(wrapper);
            await flushPromises();

            expect(mockPush).not.toHaveBeenCalled();
            const modal = wrapper.findComponent(SaveChangesModal);
            expect(modal.props("showModal")).toBe(true);
            expect(modal.props("navUrl")).toBe("/workflows/list");
        });

        it("does not navigate and keeps changes when the save-changes modal is cancelled", async () => {
            const wrapper = await mountForNav();
            await triggerHasChanges(wrapper);
            await triggerOnNavigateToList(wrapper);
            await nextTick();

            wrapper.findComponent(SaveChangesModal).vm.$emit("update:show-modal", false);
            await nextTick();

            expect(mockPush).not.toHaveBeenCalled();
            expect(mockSaveWorkflow).not.toHaveBeenCalled();
            expect(stateStore.hasChanges).toBeTruthy();
            expect(wrapper.findComponent(SaveChangesModal).props("showModal")).toBe(false);
        });

        it("navigates without saving when the save-changes modal's Don't Save is chosen", async () => {
            const wrapper = await mountForNav();
            await triggerHasChanges(wrapper);
            await triggerOnNavigateToList(wrapper);
            await nextTick();

            // "Don't Save": on-proceed emitted with forceSave=false, ignoreChanges=true
            wrapper.findComponent(SaveChangesModal).vm.$emit("on-proceed", "/workflows/list", false, true, false);
            await flushPromises();

            expect(mockSaveWorkflow).not.toHaveBeenCalled();
            expect(mockPush).toHaveBeenCalledWith("/workflows/list");
            expect(stateStore.hasChanges).toBeFalsy();
        });

        it("saves before navigating when the save-changes modal's Save is chosen", async () => {
            const wrapper = await mountForNav();
            mockSaveWorkflow.mockResolvedValue({ version: 2 });
            await triggerHasChanges(wrapper);
            await triggerOnNavigateToList(wrapper);
            await nextTick();

            // "Save": on-proceed emitted with forceSave=true, ignoreChanges=false
            wrapper.findComponent(SaveChangesModal).vm.$emit("on-proceed", "/workflows/list", true, false, false);
            await flushPromises();

            expect(mockSaveWorkflow).toHaveBeenCalled();
            expect(mockPush).toHaveBeenCalledWith("/workflows/list");
            expect(stateStore.hasChanges).toBeFalsy();
        });

        it("does not navigate if forced save fails", async () => {
            const wrapper = await mountForNav();
            mockSaveWorkflow.mockRejectedValue(new Error("boom"));
            await triggerHasChanges(wrapper);
            await triggerOnNavigateToList(wrapper);
            await nextTick();

            // "Save": on-proceed emitted with forceSave=true, ignoreChanges=false
            wrapper.findComponent(SaveChangesModal).vm.$emit("on-proceed", "/workflows/list", true, false, false);
            await flushPromises();

            expect(mockSaveWorkflow).toHaveBeenCalled();
            expect(mockPush).not.toHaveBeenCalled();

            // The modal latches `busy` on Save and only clears it when it is shown again,
            // so leaving it open here would disable Cancel/Don't Save/Save with no way
            // back but the close icon. It must close so the error modal is visible.
            expect(wrapper.findComponent(SaveChangesModal).props("showModal")).toBe(false);
        });

        it("appends the current version to the URL when appendVersion is true", async () => {
            const wrapper = await mountForNav();

            // "workflow-run" activity routes via `onRun()`, which calls
            // `onNavigate(..., false, false, true)` — appendVersion=true.
            wrapper.findComponent(activityBarStub).vm.$emit("activityClicked", "workflow-run");
            await flushPromises();

            expect(mockPush).toHaveBeenCalledWith(expect.stringContaining("&version="));
        });

        it("creates (rather than just saving) a new temp workflow when forced to save on navigate", async () => {
            // no workflowId prop => isNewTempWorkflow is true
            const wrapper = await mountForNav({ workflowId: undefined });
            const createWorkflowSpy = vi
                .spyOn(Services.prototype, "createWorkflow")
                .mockResolvedValue({ id: "new_id", name: "Unnamed Workflow", number_of_steps: 0 });
            mockSaveWorkflow.mockClear();

            await triggerHasChanges(wrapper);
            await triggerOnNavigateToList(wrapper);
            await nextTick();

            // "Save": on-proceed emitted with forceSave=true, ignoreChanges=false
            wrapper.findComponent(SaveChangesModal).vm.$emit("on-proceed", "/workflows/list", true, false, false);
            await flushPromises();

            // onCreate() is used (not a plain onSave()) to persist the brand-new workflow;
            // onCreate() itself calls routeToWorkflow(), which does its own follow-up save
            // once the workflow has a real id, so saveWorkflow is expected to run after create.
            expect(createWorkflowSpy).toHaveBeenCalled();
            expect(mockPush).toHaveBeenCalledWith("/workflows/list");
            expect(mockFlashSavedIndicator).toHaveBeenCalledOnce();
        });

        it("emits forceReload instead of pushing when navigating to the exact current route", async () => {
            mockRoute = { query: {}, fullPath: "/workflows/list" };
            const wrapper = await mountForNav();

            await triggerOnNavigateToList(wrapper);
            await flushPromises();

            expect(mockPush).not.toHaveBeenCalled();
            expect(wrapper.emitted("forceReload")).toBeTruthy();
        });

        it("does not emit forceReload when navigating to a different route", async () => {
            mockRoute = { query: {}, fullPath: "/workflows/edit" };
            const wrapper = await mountForNav();

            await triggerOnNavigateToList(wrapper);
            await flushPromises();

            expect(wrapper.emitted("forceReload")).toBeFalsy();
        });

        it("createNewWorkflow routes through onNavigate and its unsaved-changes guard", async () => {
            const wrapper = await mountForNav();

            // "workflow-create" activity routes via `createNewWorkflow()`, which
            // calls `onNavigate("/workflows/edit")` with no unsaved changes.
            wrapper.findComponent(activityBarStub).vm.$emit("activityClicked", "workflow-create");
            await flushPromises();

            expect(mockPush).toHaveBeenCalledWith("/workflows/edit");
        });
    });
});
