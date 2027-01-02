from typing import Any

from selenium.webdriver.common.keys import Keys

from .framework import (
    managed_history,
    retry_assertion_during_transitions,
    RunsWorkflows,
    selenium_test,
    SeleniumTestCase,
)

# The default of Condition is the one the workflow editor gives to a new column for text.
WORKFLOW = """
class: GalaxyWorkflow
inputs:
  input1:
    type: collection
    collection_type: sample_sheet
    column_definitions:
    - type: int
      name: Replicate
      optional: true
    - type: boolean
      name: Treated
      optional: true
    - type: string
      name: Condition
      optional: true
      default_value: ""
      restrictions: [wt, mut]
    - type: string
      name: Batch
      optional: true
      validators:
      - type: length
        min: 1
    - type: element_identifier
      name: Control
      optional: true
    - type: string
      name: Note
      optional: true
steps:
  as_table:
    tool_id: __SAMPLE_SHEET_TO_TABULAR__
    in:
      input: input1
"""
COLUMNS = ["Replicate", "Treated", "Condition", "Batch", "Control", "Note"]


class TestSampleSheetEmptyCells(SeleniumTestCase, RunsWorkflows):
    """Import sample sheets with empty cells in optional columns in the run form of a workflow."""

    ensure_registered = True

    @selenium_test
    @managed_history
    def test_pasted_table(self):
        self._open_pasted_table(
            [
                ["URI", "Element identifier", *COLUMNS],
                [self._link("wt_1"), "wt_1", "1", "true", "wt", "monday", "mut_1", "first"],
                [self._link("mut_1"), "mut_1", "", "", "", "", "", ""],
            ]
        )
        self._assert_row_shows(0, ["1", None, "wt", "monday", "mut_1", "first"])
        self._assert_row_shows(1, ["", None, "", "", "", ""])
        self._clear_cell(0, "Batch")
        self._assert_row_shows(0, ["1", None, "wt", "", "mut_1", "first"])
        self.screenshot("sample_sheet_empty_cells_pasted_table")
        self._import_and_check_samples(
            {"wt_1": [1, True, "wt", None, "mut_1", "first"], "mut_1": [None, None, None, None, None, ""]}
        )

    @selenium_test
    @managed_history
    def test_cells_left_alone(self):
        self._open_pasted_table([[self._link("wt_1")]])
        self._assert_row_shows(0, ["", None, "", "", "", ""])
        self.screenshot("sample_sheet_empty_cells_left_alone")
        self._import_and_check_samples({"wt_1": [None, False, None, None, None, ""]})

    def _link(self, name: str) -> str:
        return f"{self.dataset_populator.base64_url_for_bytes(b'hello world')}/{name}.txt"

    def _open_pasted_table(self, rows: list[list[str]]) -> None:
        self.workflow_run_with_id(self.workflow_populator.upload_yaml_workflow(WORKFLOW))
        workflow_run = self.components.workflow_run
        workflow_run.input._(label="input1").upload.wait_for_and_click()
        sample_sheet = workflow_run.input.sample_sheet
        sample_sheet.data_import_source_from(source="pasted_table").wait_for_and_click()
        sample_sheet.wizard_next_button.wait_for_and_click()
        # Typed tabs would leave the text area.
        text = "\n".join("\t".join(row) for row in rows)
        self.set_element_value(sample_sheet.paste_table_textarea.wait_for_visible(), text)
        sample_sheet.wizard_next_button.wait_for_and_click()

    def _clear_cell(self, row_index: int, column_name: str) -> None:
        sample_sheet = self.components.workflow_run.input.sample_sheet
        sample_sheet.grid_cell(row_index=row_index, column_name=column_name).wait_for_and_double_click()
        cell_input = sample_sheet.grid_cell_input(row_index=row_index, column_name=column_name)
        # The grid only notices a change that is typed, which clear() isn't with Selenium.
        text = cell_input.wait_for_value()
        cell_input.wait_for_and_send_keys(Keys.END, Keys.BACKSPACE * len(text))
        cell_input.wait_for_and_send_enter()

    @retry_assertion_during_transitions
    def _assert_row_shows(self, row_index: int, texts: list[str | None]) -> None:
        """Check the texts of a row, except for a checkbox, which is None."""
        sample_sheet = self.components.workflow_run.input.sample_sheet
        for column_name, text in zip(COLUMNS, texts):
            if text is not None:
                cell = sample_sheet.grid_cell(row_index=row_index, column_name=column_name).wait_for_present()
                assert cell.text.strip() == text, column_name

    def _import_and_check_samples(self, samples: dict[str, list[Any]]) -> None:
        sample_sheet = self.components.workflow_run.input.sample_sheet
        sample_sheet.wizard_next_button.wait_for_and_click()
        # The form says so once the job that fetches the links is over.
        sample_sheet.collection_created_message.wait_for_visible(wait_type=self.wait_types.JOB_COMPLETION)
        history_id = self.current_history_id()
        (collection,) = self.dataset_populator.get_history_contents_of_type(history_id, "dataset_collections")
        details = self.dataset_populator.get_history_collection_details(
            history_id, content_id=collection["id"], wait=False
        )
        assert {element["element_identifier"]: element["columns"] for element in details["elements"]} == samples
