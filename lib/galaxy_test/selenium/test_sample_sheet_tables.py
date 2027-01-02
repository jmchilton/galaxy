from galaxy.selenium.smart_components import SmartComponent
from .framework import (
    managed_history,
    retry_assertion_during_transitions,
    RunsWorkflows,
    selenium_test,
    SeleniumTestCase,
)

WORKFLOW = """
class: GalaxyWorkflow
inputs:
  input1:
    type: collection
    collection_type: sample_sheet
    column_definitions:
    - type: string
      name: Condition
      optional: false
    - type: int
      name: Replicate
      optional: false
steps:
  as_table:
    tool_id: __SAMPLE_SHEET_TO_TABULAR__
    in:
      input: input1
"""
SAMPLES = [("wt_1", "wt", 1), ("wt_2", "wt", 2), ("mut_1", "mut", 1)]


class TestSampleSheetTables(SeleniumTestCase, RunsWorkflows):
    """Fill the sample sheet of a workflow input from a table that was pasted or is a dataset."""

    ensure_registered = True

    @selenium_test
    @managed_history
    def test_pasted_table(self):
        sample_sheet = self._open_sample_sheet("pasted_table")
        header = ["URI", "Element identifier", "Replicate", "Condition"]
        swapped_rows = [[uri, name, replicate, condition] for uri, name, condition, replicate in self._sample_rows()]
        self._paste([header, *swapped_rows])
        error = sample_sheet.paste_table_error.wait_for_text()
        assert 'Column 3 of the header row is "Replicate", expected "Condition"' in error
        self.screenshot("sample_sheet_table_other_columns")

        self._paste([[*row, "monday"] for row in self._sample_rows()])
        sample_sheet.paste_table_error.wait_for_absent()
        sample_sheet.wizard_next_button.wait_for_and_click()
        message = sample_sheet.missing_header_row_message.wait_for_text()
        assert "URI, Element identifier, Condition, Replicate." in message
        assert "cells after these columns are not used" in message
        self._assert_sheet_shows_samples()
        self.screenshot("sample_sheet_table_without_header_row")
        self._import_and_check_samples()

    @selenium_test
    @managed_history
    def test_dataset_with_header_row(self):
        header = ["URI", "Element identifier", "Condition", "Replicate"]
        # As a link, because Galaxy fetches pasted content that starts with one.
        content = self.dataset_populator.base64_url_for_string(self._as_text([header, *self._sample_rows()]))
        dataset = self.dataset_populator.new_dataset(
            self.current_history_id(), content=content, file_type="tabular", name="samples", wait=True
        )
        sample_sheet = self._open_sample_sheet("dataset_as_table")
        sample_sheet.dataset_selection(id=dataset["id"]).wait_for_and_click()
        sample_sheet.wizard_next_button.wait_for_and_click()
        self._assert_sheet_shows_samples()
        sample_sheet.missing_header_row_message.assert_absent()
        self.screenshot("sample_sheet_table_dataset_with_header_row")
        self._import_and_check_samples()

    def _sample_rows(self) -> list[list[str]]:
        return [
            [self.dataset_populator.base64_url_for_string(name), name, condition, str(replicate)]
            for name, condition, replicate in SAMPLES
        ]

    def _as_text(self, rows: list[list[str]]) -> str:
        return "\n".join("\t".join(row) for row in rows)

    def _open_sample_sheet(self, source: str) -> SmartComponent:
        self.workflow_run_with_id(self.workflow_populator.upload_yaml_workflow(WORKFLOW))
        return self.workflow_run_open_sample_sheet_source(source)

    def _paste(self, rows: list[list[str]]) -> None:
        # Typed tabs would leave the text area.
        textarea = self.components.workflow_run.input.sample_sheet.paste_table_textarea
        self.set_element_value(textarea.wait_for_visible(), self._as_text(rows))

    @retry_assertion_during_transitions
    def _assert_sheet_shows_samples(self) -> None:
        sample_sheet = self.components.workflow_run.input.sample_sheet
        for row_index, sample in enumerate(SAMPLES):
            for column_name, value in zip(["list_identifiers", "Condition", "Replicate"], sample):
                cell = sample_sheet.grid_cell(row_index=row_index, column_name=column_name)
                assert cell.wait_for_text() == str(value)

    def _import_and_check_samples(self) -> None:
        sample_sheet = self.components.workflow_run.input.sample_sheet
        sample_sheet.wizard_next_button.wait_for_and_click()
        # The form says so once the job that fetches the links is over.
        sample_sheet.collection_created_message.wait_for_visible(wait_type=self.wait_types.JOB_COMPLETION)
        history_id = self.current_history_id()
        (collection,) = self.dataset_populator.get_history_contents_of_type(history_id, "dataset_collections")
        details = self.dataset_populator.get_history_collection_details(
            history_id, content_id=collection["id"], wait=False
        )
        samples = [(element["element_identifier"], *element["columns"]) for element in details["elements"]]
        assert samples == SAMPLES
