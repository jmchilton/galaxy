from galaxy_test.selenium.framework import selenium_test
from ._base_interactive_tools import BaseInteractiveToolsSeleniumIntegration


class TestInteractiveToolsPagesSeleniumIntegration(BaseInteractiveToolsSeleniumIntegration):
    """The center panel's pages for interactive tools: the list of active tools and one tool's display."""

    def _open_list(self) -> None:
        # The activity opens its side panel and routes the center panel to the list.
        self.home()
        self.interactive_tools_panel_open()
        self.components.interactive_tools.list._.wait_for_visible()

    @selenium_test
    def test_interactive_tools_list_running_and_stop(self):
        entry_point = self._create_active_entry_point()

        self._open_list()
        tools = self.components.interactive_tools.list
        assert entry_point.name in tools.link(id=entry_point.id).wait_for_text()
        assert "Running" in tools.running(id=entry_point.id).wait_for_text()
        new_tab_url = tools.open_in_new_tab(id=entry_point.id).wait_for_visible().get_attribute("href")
        self._assert_entry_point_address(new_tab_url, entry_point)
        self.interactive_tools_panel_wait_for_running(entry_point.name)
        self.screenshot("interactive_tools_list_running")

        tools.stop(id=entry_point.id).wait_for_and_click()
        tools.link(id=entry_point.id).wait_for_absent()
        tools.no_active_tools.wait_for_visible()
        self.screenshot("interactive_tools_list_empty")
        # The side panel listed the tool too and shares the list's store; the server has to have stopped it too.
        self.interactive_tools_panel_active_tool(entry_point.name).wait_for_absent()
        self._assert_stopped(entry_point)

    @selenium_test
    def test_interactive_tools_list_search(self):
        found, other = (self._create_active_entry_point() for _ in range(2))

        self._open_list()
        tools = self.components.interactive_tools.list
        tools.link(id=found.id).wait_for_visible()
        tools.link(id=other.id).wait_for_visible()

        tools.search.wait_for_and_send_keys(found.name)
        tools.link(id=other.id).wait_for_absent()
        tools.link(id=found.id).wait_for_visible()

        tools.search.wait_for_and_clear_and_send_keys("no such interactive tool")
        tools.no_matching_tools.wait_for_visible()
        tools.link(id=found.id).assert_absent()
        self.screenshot("interactive_tools_list_no_match")

    @selenium_test
    def test_interactive_tool_display_of_stopped_tool(self):
        stopped = self._create_active_entry_point()
        # A tool that is still running must not be shown in the stopped one's place.
        self._create_active_entry_point()
        self._stop_entry_point(stopped)

        self.get(f"interactivetool_entry_points/{stopped.id}/display")
        frame = self.components.interactive_tools.frame
        # The same alert reports a failed request for the active tools; make sure it is the missing tool.
        assert "not found" in frame.error.wait_for_text()
        frame._.assert_absent()
        self.screenshot("interactive_tool_frame_not_found")
