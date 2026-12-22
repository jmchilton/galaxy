"""The layout on a phone-sized screen, where the side panels cover the center panel."""

from galaxy.selenium.driver_factory import MOBILE_WINDOW_WIDTH
from galaxy_test.base.workflow_fixtures import WORKFLOW_RENAME_ON_INPUT
from .framework import (
    retry_assertion_during_transitions,
    RunsWorkflows,
    selenium_test,
    SeleniumTestCase,
)

EDITOR_WORKFLOW = """
class: GalaxyWorkflow
inputs:
  input1: data
steps:
  first_cat:
    tool_id: cat1
    in:
      input1: input1
"""

RUN_TEST_DATA = """
input1: |
  1\t2
"""

# How much of the workflow canvas an element covers, as [width, height] ratios.
COVERS_CANVAS_JS = """
const canvas = document.querySelector("#workflow-canvas").getBoundingClientRect();
const element = document.querySelector(arguments[0]).getBoundingClientRect();
return [element.width / canvas.width, element.height / canvas.height];
"""

STEP_COUNT_JS = """
return document.querySelectorAll("#workflow-canvas .workflow-node").length;
"""

WIDTHS_JS = """
return {
    layout: document.documentElement.clientWidth,
    content: document.documentElement.scrollWidth,
    center: Math.round(document.querySelector("#center").getBoundingClientRect().width),
};
"""

# Whether the middle of an element shows the element, and not something that covers it.
SHOWS_JS = """
const element = document.querySelector(arguments[0]);
const box = element.getBoundingClientRect();
return element.contains(document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2));
"""

# The side panel a wide window opens with, as local storage has it for each user of this browser.
REMEMBERED_SIDE_PANEL_JS = """
return Object.keys(localStorage)
    .filter((key) => key.startsWith("activity-store-current-side-bar-default-"))
    .map((key) => localStorage.getItem(key));
"""


class TestPhoneLayout(SeleniumTestCase, RunsWorkflows):
    mobile_viewport = True
    ensure_registered = True

    @selenium_test
    def test_run_tool_and_view_dataset(self):
        self.dataset_populator.new_dataset(self.current_history_id(), content="1\t2\n", name="phone input", wait=True)
        self.home()
        self._assert_center_panel_fills_screen()

        # The tool panel covers the center panel and gives way to the tool form.
        self.tool_open("cat1")
        self.components.tool_form.execute.wait_for_visible()
        self.components._.toolbox_panel.wait_for_absent_or_hidden()
        self._assert_center_panel_fills_screen()
        self.tool_form_execute()
        self.components.tool_form.run_outputs.wait_for_visible()

        # So does the history panel, which the bottom bar opens.
        history_panel = self.components.history_panel
        history_panel._.wait_for_absent_or_hidden()
        self.history_panel_open_compact()
        self.history_panel_wait_for_hid_ok(2)
        self.display_dataset(2)
        history_panel._.wait_for_absent_or_hidden()
        self._assert_center_panel_fills_screen()

        # The panels that opened and closed here are not what a wide window remembers.
        assert "closed" not in self.execute_script(REMEMBERED_SIDE_PANEL_JS)

    @selenium_test
    def test_history_item_opened_again(self):
        self.dataset_populator.new_dataset(self.current_history_id(), content="1\t2\n", name="phone again", wait=True)
        self.home()
        history_panel = self.components.history_panel

        # The second round asks for the page that is already showing, which uncovers it all the same.
        for _ in range(2):
            self.history_panel_open_compact()
            self.history_panel_wait_for_hid_ok(1)
            self.history_panel_item_component(hid=1).edit_button.wait_for_and_click()
            history_panel._.wait_for_absent_or_hidden()
            self.components.edit_dataset_attributes._.wait_for_visible()

    @selenium_test
    def test_invocation_list(self):
        self.workflow_populator.run_workflow(
            WORKFLOW_RENAME_ON_INPUT, history_id=self.current_history_id(), assert_ok=True, wait=True
        )
        self.get("workflows/invocations")
        invocations = self.components.invocations
        invocations.invocations_table.wait_for_visible()
        self._assert_center_panel_fills_screen()

        # Each invocation is a card. Of the column headers, those that sort or filter are left.
        invocations.actions_column_header.wait_for_absent_or_hidden()
        invocations.sortable_column_header.wait_for_visible()
        invocations.column_filter_toggle(key="workflow_id").wait_for_visible()

        # The search takes no room until it is asked for.
        invocations.search_input.wait_for_absent_or_hidden()
        invocations.search_toggle.wait_for_and_click()
        invocations.search_input.wait_for_visible()

    @selenium_test
    def test_history_search_behind_toggle(self):
        history_id = self.current_history_id()
        self.dataset_populator.new_dataset(history_id, content="1\n", name="phone apple", wait=True)
        self.dataset_populator.new_dataset(history_id, content="2\n", name="phone pear", wait=True)
        self.home()
        history_panel = self.components.history_panel
        self.history_panel_open_compact()
        self.history_panel_wait_for_hid_ok(2)

        # The search takes no room until it is asked for.
        history_panel.search.wait_for_absent_or_hidden()
        history_panel.search_toggle.wait_for_and_click()
        history_panel.search.wait_for_and_send_keys("apple")
        self.history_panel_wait_for_hid_hidden(2)

        # Closing it gives the room back and keeps the query, which the toggle then marks.
        history_panel.search_toggle.wait_for_and_click()
        history_panel.search.wait_for_absent_or_hidden()
        self._assert_search_toggle_active(history_panel.search_toggle, "true")
        self.history_panel_wait_for_hid_hidden(2)

        # The query is still in the field, where it is cleared.
        history_panel.search_toggle.wait_for_and_click()
        assert history_panel.search.wait_for_value() == "apple"
        history_panel.search_reset.wait_for_and_click()
        self.history_panel_wait_for_hid_ok(2)
        history_panel.search_toggle.wait_for_and_click()
        self._assert_search_toggle_active(history_panel.search_toggle, "false")

    @selenium_test
    def test_side_panel_covers_workflow_list(self):
        self.get("workflows/list")
        # The search toggle is with the other controls of the list, which are a layer of their own.
        search_toggle = self.components.workflows.search_toggle
        search_toggle.wait_for_visible()
        assert self.execute_script(SHOWS_JS, search_toggle.selector)

        # No layer of the center panel shows through a side panel.
        self.open_toolbox()
        assert not self.execute_script(SHOWS_JS, search_toggle.selector)

    @selenium_test
    def test_published_history(self):
        history_id = self.current_history_id()
        self.dataset_populator.new_dataset(history_id, content="1\t2\n", name="phone published", wait=True)
        self.dataset_populator.make_public(history_id)
        self.get(f"published/history?id={history_id}")

        # A published item has the same shell, with what the side panel says about it below the item.
        history_view = self.components.history_view
        history_view.published_in_center.wait_for_visible()
        self._assert_center_panel_fills_screen()
        about = history_view.published_about.wait_for_visible()
        assert "About this History" in about.text

    @selenium_test
    def test_workflow_editor(self):
        workflow_id = self.workflow_populator.upload_yaml_workflow(EDITOR_WORKFLOW, name="phone editor")
        self.get(f"workflows/edit?id={workflow_id}")
        editor = self.components.workflow_editor
        editor.canvas_body.wait_for_visible()
        editor.node._(label="first_cat").wait_for_visible()

        # The canvas has the screen: the attributes panel, which a wide screen opens with, is closed.
        editor.side_panel.wait_for_absent_or_hidden()
        self._assert_center_panel_fills_screen()

        # A side panel covers the canvas and gives way to the step it inserts.
        self.workflow_editor_add_input()
        editor.inputs.activity_panel.wait_for_absent_or_hidden()
        editor.node._(label="Input Dataset").wait_for_visible()
        editor.node_inspector.wait_for_absent_or_hidden()

        # A tap on a step selects it. Its form opens from the bar of the selected step, over the
        # lower part of the canvas, and expands to cover all of it.
        editor.node._(label="first_cat").title.wait_for_and_click()
        editor.step_action_bar.wait_for_visible()
        editor.node_inspector.wait_for_absent_or_hidden()
        editor.edit_selected_step.wait_for_and_click()
        editor.node_inspector.wait_for_visible()
        editor.step_action_bar.wait_for_absent_or_hidden()
        self._assert_covers_canvas(editor.node_inspector.selector, height=(0.4, 0.7))
        editor.node_inspector_expand.wait_for_and_click()
        self._assert_covers_canvas(editor.node_inspector.selector, height=(0.99, 1.01))
        editor.save_button.wait_for_visible()

        # Closing the form leaves the step selected.
        editor.node_inspector_close.wait_for_and_click()
        editor.node_inspector.wait_for_absent_or_hidden()
        editor.step_action_bar.wait_for_visible()
        editor.deselect_step.wait_for_and_click()
        editor.step_action_bar.wait_for_absent_or_hidden()

    @selenium_test
    def test_run_workflow_and_view_invocation(self):
        history_id, inputs = self.workflow_run_setup_inputs(RUN_TEST_DATA)
        workflow_id = self.workflow_populator.upload_yaml_workflow(EDITOR_WORKFLOW, name="phone run")
        self.get(f"workflows/run?id={workflow_id}")

        # The run form fills the screen, and nothing covers its Run button.
        workflow_run = self.components.workflow_run
        workflow_run.run_workflow.wait_for_visible()
        self._assert_center_panel_fills_screen()
        assert self.execute_script(SHOWS_JS, workflow_run.run_workflow.selector)
        self.workflow_run_specify_inputs(inputs)
        self.workflow_run_submit()

        # Submitting opens the invocation, which fills the screen as well.
        self.components.invocations.state_details.wait_for_visible()
        self._assert_center_panel_fills_screen()
        self.workflow_populator.wait_for_history_workflows(history_id, expected_invocation_count=1)

    @selenium_test
    def test_workflow_editor_connection_sheet(self):
        workflow_id = self.workflow_populator.upload_yaml_workflow(EDITOR_WORKFLOW, name="phone connections")
        self.get(f"workflows/edit?id={workflow_id}")
        editor = self.components.workflow_editor
        first_cat = editor.node._(label="first_cat")
        first_cat.wait_for_visible()
        self.workflow_editor_assert_connected("input1#output", "first_cat#input1")

        # A tap on an input row of the selected step lists what it is connected to as a sheet,
        # which disconnects it and closes.
        first_cat.title.wait_for_and_click()
        editor.step_action_bar.wait_for_visible()
        first_cat.input_row(name="input1").wait_for_and_click()
        editor.connection_sheet.wait_for_visible()
        editor.connection_sheet_choice(label="Disconnect from output of step 1: input1").wait_for_and_click()
        editor.connection_sheet.wait_for_absent()
        self.workflow_editor_assert_not_connected("input1#output", "first_cat#input1")

        # The same sheet lists the outputs the input can take.
        first_cat.input_row(name="input1").wait_for_and_click()
        editor.connection_sheet_choice(label="Connect to output of step 1: input1").wait_for_and_click()
        editor.connection_sheet.wait_for_absent()
        self.workflow_editor_assert_connected("input1#output", "first_cat#input1")

        # The connection made through the sheet is saved with the workflow.
        self.assert_workflow_has_changes_and_save()
        workflow = self.workflow_populator.download_workflow(workflow_id)
        cat_step = next(step for step in workflow["steps"].values() if step["label"] == "first_cat")
        connection = cat_step["input_connections"]["input1"]
        connections = connection if isinstance(connection, list) else [connection]
        assert [c["output_name"] for c in connections] == ["output"], connections

        # Duplicate and Delete of the bar act on the selected step, which stays the original.
        editor.step_action_bar.wait_for_visible()
        assert self.execute_script(STEP_COUNT_JS) == 2
        editor.duplicate_selected_step.wait_for_and_click()
        self._wait_for_step_count(3)
        editor.delete_selected_step.wait_for_and_click()
        first_cat.wait_for_absent()
        self._wait_for_step_count(2)
        editor.step_action_bar.wait_for_absent_or_hidden()

    @retry_assertion_during_transitions
    def _assert_search_toggle_active(self, search_toggle, active: str):
        assert search_toggle.wait_for_visible().get_attribute("data-active") == active

    @retry_assertion_during_transitions
    def _assert_covers_canvas(self, selector: str, height: tuple[float, float]):
        # The sheet animates into place, and its edges land on fractions of a pixel.
        covered_width, covered_height = self.execute_script(COVERS_CANVAS_JS, selector)
        assert abs(covered_width - 1) < 0.01 and height[0] < covered_height < height[1], (covered_width, covered_height)

    @retry_assertion_during_transitions
    def _wait_for_step_count(self, count: int):
        assert self.execute_script(STEP_COUNT_JS) == count

    @selenium_test
    def test_page_editor(self):
        page = self.dataset_populator.new_page(
            slug="phone-page", title="Phone page", content_format="markdown", content="# Results\n"
        )
        self.get(f"pages/editor?id={page['id']}")
        editor = self.components.pages.editor
        editor.markdown_editor.wait_for_visible()
        self._assert_center_panel_fills_screen()

        # The toolbox covers the text, so it starts out closed and closes once it has been used.
        editor.toolbox.wait_for_absent_or_hidden()
        editor.insert_button.wait_for_and_click()
        editor.toolbox_tools.wait_for_visible()
        editor.toolbox_heading.wait_for_and_click()
        editor.toolbox.wait_for_absent_or_hidden()
        editor.markdown_editor.wait_for_visible()

    def _assert_center_panel_fills_screen(self):
        widths = self.execute_script(WIDTHS_JS)
        # Without a viewport meta tag a phone lays the page out about 980px wide and shrinks it.
        assert widths["layout"] == MOBILE_WINDOW_WIDTH, widths
        assert widths["content"] <= widths["layout"], widths
        assert widths["center"] == widths["layout"], widths
