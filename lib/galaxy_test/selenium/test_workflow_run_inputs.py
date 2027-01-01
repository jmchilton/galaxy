"""Selenium tests for workflow run input selection and filtering."""

import tempfile

from .framework import (
    managed_history,
    retry_assertion_during_transitions,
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
    def test_sample_sheet_numbers_repeated_file_names(self):
        """Files with the same name become separate samples, whose names can be changed but not repeated."""
        history_id = self.current_history_id()
        self._paste_into_sample_sheet(
            [f"{self._url_for(sample)}/{sample}/quant.sf" for sample in ("sample1", "sample2")]
        )
        self._assert_sheet_identifiers(["quant", "quant_2"])
        self.screenshot("workflow_run_sample_sheet_numbered_identifiers")

        self._rename_sheet_row(1, "quant")
        self._assert_toast("Element identifier values must be unique")
        self._assert_sheet_identifiers(["quant", "quant_2"])
        self._rename_sheet_row(1, "other")

        self._import_sample_sheet()
        self._assert_imported(history_id, {"quant": "sample1", "other": "sample2"})

    @selenium_test
    @managed_history
    def test_sample_sheet_with_repeated_identifiers_is_not_imported(self):
        """The form says what is wrong with repeated identifiers of a pasted table, and they can be corrected."""
        history_id = self.current_history_id()
        sample_sheet = self._paste_into_sample_sheet(
            [f"{self._url_for(sample)}/{sample}.sf control" for sample in ("sample1", "sample2")]
        )
        self._assert_sheet_identifiers(["control", "control"])

        sample_sheet.wizard_next_button.wait_for_and_click()
        self._assert_toast('must be unique, but "control" is used for')
        self.screenshot("workflow_run_sample_sheet_repeated_identifiers")
        # An import would have taken the sheet away.
        self._assert_sheet_identifiers(["control", "control"])

        self._rename_sheet_row(1, "treated")
        self._import_sample_sheet()
        self._assert_imported(history_id, {"control": "sample1", "treated": "sample2"})

    @selenium_test
    @managed_history
    def test_uploaded_sample_sheet_with_repeated_file_names(self):
        """Samples of an uploaded sheet keep their identifiers, also if a column gives their files the same name."""
        history_id = self.current_history_id()
        sample_sheet = self._open_sample_sheet_source_of_new_workflow("workbook")
        with tempfile.NamedTemporaryFile("w", suffix=".tsv") as workbook:
            workbook.write("URI\tElement identifier\tcondition\tName\n")
            for sample in ("sample1", "sample2"):
                workbook.write(f"{self._url_for(sample)}\t{sample}\tnone\treads\n")
            workbook.flush()
            sample_sheet.workbook_upload_input.wait_for_present().send_keys(workbook.name)
            self._assert_sheet_identifiers(["sample1", "sample2"])
        self.screenshot("workflow_run_sample_sheet_uploaded")

        self._import_sample_sheet()
        self._assert_imported(history_id, {"sample1": "sample1", "sample2": "sample2"})

    def _url_for(self, content: str) -> str:
        """Link to a file with this content. Tests can add a file name to it.

        Galaxy stops reading base64 at its padding, which "sample1" and "sample2" have with the line break.
        """
        return self.dataset_populator.base64_url_for_string(f"{content}\n")

    def _open_sample_sheet_source_of_new_workflow(self, source: str):
        """Open the sample sheet form of a workflow with one column, and go on to the step of the source."""
        workflow_id = self.workflow_populator.upload_yaml_workflow(
            f"""
class: GalaxyWorkflow
inputs:
  {INPUT_LABEL}:
    type: collection
    collection_type: sample_sheet
    column_definitions:
    - type: string
      name: condition
      default_value: none
      optional: false
steps: []
"""
        )
        self.workflow_run_with_id(workflow_id)
        return self._open_sample_sheet_source(source)

    def _paste_into_sample_sheet(self, lines: list[str]):
        """Paste links into the sample sheet form of a workflow, and go on to the sheet."""
        sample_sheet = self._open_sample_sheet_source_of_new_workflow("pasted_table")
        sample_sheet.paste_table_textarea.wait_for_and_send_keys("\n".join(lines))
        sample_sheet.wizard_next_button.wait_for_and_click()
        return sample_sheet

    def _import_sample_sheet(self):
        """Import the samples of the sheet, and wait until the form says that the collection exists."""
        sample_sheet = self.components.workflow_run.input.sample_sheet
        sample_sheet.wizard_next_button.wait_for_and_click()
        sample_sheet.collection_created_message.wait_for_present(wait_type=self.wait_types.JOB_COMPLETION)

    def _sheet_identifier_cell(self, row_index: int):
        sample_sheet = self.components.workflow_run.input.sample_sheet
        return sample_sheet.grid_cell(row_index=row_index, column_name="list_identifiers")

    @retry_assertion_during_transitions
    def _assert_sheet_identifiers(self, identifiers: list[str]):
        assert [self._sheet_identifier_cell(row).wait_for_text() for row in range(len(identifiers))] == identifiers

    def _rename_sheet_row(self, row_index: int, identifier: str):
        self._sheet_identifier_cell(row_index).wait_for_and_double_click()
        sample_sheet = self.components.workflow_run.input.sample_sheet
        editor = sample_sheet.grid_cell_input(row_index=row_index, column_name="list_identifiers")
        # The editor opens with its text selected, so typing replaces it.
        editor.wait_for_and_send_keys(identifier)
        self.send_enter(editor.wait_for_visible())
        editor.wait_for_absent()

    def _assert_toast(self, text: str):
        message = self.components.toast.message.wait_for_text()
        assert text in message, message

    def _assert_imported(self, history_id: str, content_by_identifier: dict[str, str]):
        collection = self.dataset_populator.get_history_collection_details(history_id, hid=1)
        imported = {
            element["element_identifier"]: self.dataset_populator.get_history_dataset_content(
                history_id, dataset_id=element["object"]["id"]
            ).strip()
            for element in collection["elements"]
        }
        assert imported == content_by_identifier

    def _open_collection_selection_dialog(self):
        """Open collection selection dialog for given input."""
        return self._open_sample_sheet_source("collection")

    def _open_sample_sheet_source(self, source: str):
        """Open the sample sheet form of the input, and go on to the step of the source."""
        workflow_run = self.components.workflow_run
        input = workflow_run.input._(label=INPUT_LABEL)
        input.upload.wait_for_and_click()
        sample_sheet = workflow_run.input.sample_sheet
        sample_sheet._.wait_for_present()
        sample_sheet.data_import_source_from(source=source).wait_for_and_click()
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
