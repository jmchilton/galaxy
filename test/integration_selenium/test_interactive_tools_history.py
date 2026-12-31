from galaxy_test.selenium.framework import (
    managed_history,
    selenium_test,
)
from ._base_interactive_tools import (
    BaseInteractiveToolsSeleniumIntegration,
    StubbedEntryPoint,
)


class TestInteractiveToolsHistorySeleniumIntegration(BaseInteractiveToolsSeleniumIntegration):
    """A running interactive tool's output dataset in the history panel."""

    def _create_running_tool_with_output(self) -> StubbedEntryPoint:
        """Make an uploaded dataset, hid 1 of the current history, the output of a running tool.

        Returns once the history panel shows that dataset as a running tool's.
        """
        history_id = self.current_history_id()
        hda = self.dataset_populator.new_dataset(history_id, content="interactive tool output", wait=True)
        entry_point = self._create_active_entry_point(output_hda_id=hda["id"])

        self.home()
        self.history_panel_wait_for_hid_ok(1)
        item = self.history_panel_item_component(hid=1)
        item.stop_interactive_tool_button.wait_for_visible(wait_type=self.wait_types.GIE_SPAWN)
        return entry_point

    @selenium_test
    @managed_history
    def test_history_item_stops_interactive_tool(self):
        entry_point = self._create_running_tool_with_output()
        item = self.history_panel_item_component(hid=1)
        self.screenshot("interactive_tool_history_item")

        item.stop_interactive_tool_button.wait_for_and_click()
        item.stop_interactive_tool_button.wait_for_absent()
        self._assert_stopped(entry_point)
        # The stop button stood in for Delete, which also carries the delete-btn class; Delete is back now.
        item.delete_button.wait_for_visible()

    @selenium_test
    @managed_history
    def test_history_item_display_opens_interactive_tool(self):
        entry_point = self._create_running_tool_with_output()

        self._record_window_open()
        self.history_panel_item_component(hid=1).display_button.wait_for_and_click()
        address, target = self._wait_for_window_open()
        self._assert_entry_point_address(address, entry_point)
        assert target == "_blank"
