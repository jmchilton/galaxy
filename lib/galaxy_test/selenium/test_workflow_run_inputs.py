"""Selenium tests for workflow run input selection and filtering."""

from galaxy.selenium.keys import Key
from .framework import (
    managed_history,
    selenium_test,
    SeleniumTestCase,
)

INPUT_LABEL = "input1"


class TestWorkflowRunInputs(SeleniumTestCase):
    """Tests for workflow run input collection filtering."""

    ensure_registered = True

    @selenium_test
    @managed_history
    def test_sample_sheet_from_existing_filters_on_collection_type(self):
        """Verify collection selection dialog only shows compatible types."""
        workflow_run = self.components.workflow_run
        sample_sheet = workflow_run.input.sample_sheet

        # 1. Create fixtures - for each test one that matches the filter and one that does.
        history_id = self.current_history_id()
        flat_list_id = self.dataset_collection_populator.create_list_in_history(
            history_id, name="flat_list", wait=True
        ).json()["output_collections"][0]["id"]
        paired_list_id = self.dataset_collection_populator.create_list_of_pairs_in_history(
            history_id, name="paired_list", wait=True
        ).json()["output_collections"][0]["id"]

        # 2. Navigate home to see complete collections
        self.home()

        # 3. Setup workflow with sample_sheet:paired input
        id = self._setup_sample_sheet_paired_workflow()
        self.workflow_run_with_id(id)
        self._open_collection_selection_dialog()

        # 5. Assert compatible collection IS present
        sample_sheet.collection_selection(id=paired_list_id).wait_for_present()

        # 6. Assert incompatible collection is NOT present
        sample_sheet.collection_selection(id=flat_list_id).assert_absent()

        # 7. Repeat with inverted checks for flat sample_sheet
        id = self._setup_sample_sheet_flat_workflow()
        self.workflow_run_with_id(id)
        self._open_collection_selection_dialog()
        sample_sheet.collection_selection(id=flat_list_id).wait_for_present()
        sample_sheet.collection_selection(id=paired_list_id).assert_absent()

    @selenium_test
    @managed_history
    def test_sample_sheet_from_existing_collection_with_keyboard(self):
        """The sample sheet builder's cards and collection dialog work without a mouse."""
        self.dataset_collection_populator.create_list_in_history(
            self.current_history_id(), name="flat_list", contents=[("reads", "ACGT")], wait=True
        )
        self.home()
        self.workflow_run_with_id(self._setup_sample_sheet_flat_workflow())
        sample_sheet = self._open_sample_sheet_wizard()
        sample_sheet.data_import_source_from(source="collection").wait_for_visible()

        self.press(Key.SPACE, element=self.tab_to("Pasted Table"))
        sample_sheet.data_import_source_selected(source="pasted_table").wait_for_present()
        self.tab_to("An Existing Collection")
        self.screenshot("sample_sheet_source_card_focused")
        self.press(Key.ENTER)
        sample_sheet.data_import_source_selected(source="collection").wait_for_present()
        self.press(Key.ENTER, element=self.tab_to("Next"))

        sample_sheet.collection_dialog.wait_for_visible()
        self.press(Key.ESCAPE)
        sample_sheet.collection_dialog.wait_for_absent_or_hidden()
        self.press(Key.ENTER, element=self.tab_to("Select collection", exact=True))
        sample_sheet.collection_dialog.wait_for_visible()
        self.tab_to_row("flat_list")
        self.screenshot("sample_sheet_collection_dialog_name_focused")
        self.press(Key.ENTER)
        sample_sheet.collection_dialog.wait_for_absent_or_hidden()
        identifier_cell = sample_sheet.grid_cell(row_index=0, column_name="model-object-identifier")
        assert identifier_cell.wait_for_text() == "reads"

    def _open_sample_sheet_wizard(self):
        """Open the sample sheet builder of the workflow input."""
        workflow_run = self.components.workflow_run
        workflow_run.input._(label=INPUT_LABEL).upload.wait_for_and_click()
        sample_sheet = workflow_run.input.sample_sheet
        sample_sheet._.wait_for_present()
        return sample_sheet

    def _open_collection_selection_dialog(self):
        """Open collection selection dialog for given input."""
        sample_sheet = self._open_sample_sheet_wizard()
        sample_sheet.data_import_source_from(source="collection").wait_for_and_click()
        sample_sheet.wizard_next_button.wait_for_and_click()
        return sample_sheet

    def _setup_sample_sheet_paired_workflow(self):
        """Create minimal workflow with sample_sheet:paired input."""
        return self._setup_single_input_workflow(collection_type="sample_sheet:paired")

    def _setup_sample_sheet_flat_workflow(self):
        """Create minimal workflow with sample_sheet (flat) input."""
        return self._setup_single_input_workflow(collection_type="sample_sheet")

    def _setup_single_input_workflow(self, collection_type: str):
        workflow_content = f"""
class: GalaxyWorkflow
inputs:
    {INPUT_LABEL}:
        type: collection
        collection_type: {collection_type}
steps: []
"""
        workflow_id = self.workflow_populator.upload_yaml_workflow(workflow_content)
        return workflow_id
