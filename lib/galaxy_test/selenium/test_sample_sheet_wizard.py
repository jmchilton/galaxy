from galaxy.selenium.smart_components import SmartTarget
from .framework import (
    managed_history,
    RunsWorkflows,
    selenium_test,
    SeleniumTestCase,
)

WORKFLOW_SAMPLE_SHEET_INPUT = """
class: GalaxyWorkflow
inputs:
  input1:
    type: collection
    collection_type: sample_sheet
    column_definitions:
    - {name: Condition, type: string, optional: false}
    - {name: Replicate, type: int, optional: true}
steps:
  as_table:
    tool_id: __SAMPLE_SHEET_TO_TABULAR__
    in:
      input: input1
"""


class TestSampleSheetWizard(SeleniumTestCase, RunsWorkflows):
    ensure_registered = True

    @selenium_test
    @managed_history
    def test_pasted_sheet_layout(self):
        self._open_wizard()
        sample_sheet = self.components.workflow_run.input.sample_sheet

        self._choose_source("pasted_table")
        self._assert_inside_step(sample_sheet.paste_table_textarea)

        self._paste_rows()
        self._assert_contents_fit(sample_sheet.grid_cell(row_index=1, column_name="list_identifiers"))

    @selenium_test
    @managed_history
    def test_pasted_sheet_layout_narrow_window(self):
        # Half a laptop screen: still the desktop layout, with the history panel open.
        self.set_window_size(800, 900)
        self._open_wizard()
        sample_sheet = self.components.workflow_run.input.sample_sheet

        self._assert_inside(sample_sheet.wizard_steps_row, sample_sheet.wizard_steps)
        self._assert_cards_are_readable(sample_sheet.source_cards)
        self.screenshot("sample_sheet_wizard_narrow_source")

        self._choose_source("workbook")
        self._assert_cards_are_readable(sample_sheet.workbook_cards)
        self.screenshot("sample_sheet_wizard_narrow_workbook")
        sample_sheet.wizard_back_button.wait_for_and_click()

        self._choose_source("pasted_table")
        self._assert_inside_step(sample_sheet.paste_table_textarea)
        self.screenshot("sample_sheet_wizard_narrow_paste_box")

        self._paste_rows()
        self._assert_contents_fit(sample_sheet.grid_cell(row_index=1, column_name="list_identifiers"))
        self.screenshot("sample_sheet_wizard_narrow_table")

        self.scroll_into_view(sample_sheet.sheet_options.wait_for_visible())
        self._assert_inside_step(sample_sheet.sheet_options)
        # An option can be inside the step with its menu over the next one.
        self._assert_contents_fit(sample_sheet.sheet_options)
        self.screenshot("sample_sheet_wizard_narrow_options")

    @selenium_test
    @managed_history
    def test_steps_fit_between_side_panels(self):
        # With both side panels open a single numbered step is wider than the wizard.
        self.set_window_size(1010, 900)
        self._open_wizard()
        self.open_toolbox()
        self.components._.toolbox_panel.wait_for_visible()
        sample_sheet = self.components.workflow_run.input.sample_sheet
        self._assert_inside(sample_sheet.wizard_steps_row, sample_sheet.wizard_steps)
        self.screenshot("sample_sheet_wizard_between_side_panels")

    @selenium_test
    @managed_history
    def test_upload_wizard_cards_narrow_window(self):
        # The upload wizard has the same kinds of cards, and more of them in a row.
        self.set_window_size(800, 900)
        self.get("rules")
        self.components.tools.activity.wait_for_and_click()
        self.components._.toolbox_panel.wait_for_absent_or_hidden()
        sample_sheet = self.components.workflow_run.input.sample_sheet

        self.components.upload.creating_what(what="collections").wait_for_and_click()
        sample_sheet.wizard_next_button.wait_for_and_click()
        self._assert_cards_are_readable(sample_sheet.source_cards)
        self.screenshot("upload_wizard_narrow_source")

        self._choose_source("workbook")
        # First comes a step for choosing the type of collection.
        sample_sheet.wizard_next_button.wait_for_and_click()
        self._assert_cards_are_readable(sample_sheet.workbook_cards)
        self.screenshot("upload_wizard_narrow_workbook")

    def _open_wizard(self) -> None:
        self.workflow_run_open_workflow(WORKFLOW_SAMPLE_SHEET_INPUT)
        workflow_run = self.components.workflow_run
        workflow_run.input._(label="input1").upload.wait_for_and_click()
        workflow_run.input.sample_sheet.data_import_source_from(source="pasted_table").wait_for_visible()

    def _choose_source(self, source: str) -> None:
        sample_sheet = self.components.workflow_run.input.sample_sheet
        sample_sheet.data_import_source_from(source=source).wait_for_and_click()
        sample_sheet.wizard_next_button.wait_for_and_click()

    def _paste_rows(self) -> None:
        sample_sheet = self.components.workflow_run.input.sample_sheet
        base_url = self.dataset_populator.base64_url_for_bytes(b"hello world")
        # Not tab separated: Selenium presses the Tab key for a tab and leaves the text area.
        rows = [f"{base_url}/{name}.fastq.gz {name}" for name in ["SRR5680995", "SRR5680996"]]
        sample_sheet.paste_table_textarea.wait_for_and_send_keys("\n".join(rows))
        sample_sheet.wizard_next_button.wait_for_and_click()
        sample_sheet.grid_cell(row_index=1, column_name="list_identifiers").wait_for_visible()

    def _assert_inside_step(self, target: SmartTarget) -> None:
        self._assert_inside(self.components.workflow_run.input.sample_sheet.wizard_step_content, target)

    def _assert_inside(self, container: SmartTarget, target: SmartTarget) -> None:
        container_element = container.wait_for_visible()
        target.wait_for_visible()
        sticking_out = self.execute_script(
            """
            const [container, ...elements] = Array.from(arguments, (element) => element.getBoundingClientRect());
            return elements
                .filter(({ left, right }) => left < container.left || right > container.right)
                .map(({ left, right }) => `${left} to ${right}, container ${container.left} to ${container.right}`);
            """,
            container_element,
            *target.all(),
        )
        assert not sticking_out, f"{target.description} sticks out of {container.description}: {sticking_out}"

    def _assert_cards_are_readable(self, target: SmartTarget) -> None:
        self._assert_inside_step(target)
        for card in target.all():
            width = self.execute_script("return arguments[0].offsetWidth;", card)
            assert width >= 110, f"{target.description} is squeezed to {width}px"

    def _assert_contents_fit(self, target: SmartTarget) -> None:
        target.wait_for_visible()
        for element in target.all():
            too_wide = self.execute_script("return arguments[0].scrollWidth > arguments[0].clientWidth;", element)
            assert not too_wide, f"{target.description} is too narrow for its contents: {element.text}"
