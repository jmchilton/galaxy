from galaxy_test.selenium.framework import selenium_test
from ._base_interactive_tools import BaseInteractiveToolsSeleniumIntegration


class TestInteractiveToolsPanelSeleniumIntegration(BaseInteractiveToolsSeleniumIntegration):
    @selenium_test
    def test_interactive_tools_panel_running_and_stop(self):
        entry_point = self._create_active_entry_point()

        self.home()
        self.interactive_tools_panel_open()
        self.interactive_tools_panel_wait_for_running(entry_point.name)
        active_tool = self.interactive_tools_panel_active_tool(entry_point.name)
        assert "Running" in active_tool.wait_for_text()
        new_tab_url = active_tool.open_in_new_tab.wait_for_visible().get_attribute("href")
        self._assert_entry_point_address(new_tab_url, entry_point)
        self.screenshot("interactive_tools_panel_running")

        self.interactive_tools_panel_stop_tool(entry_point.name)
        self.screenshot("interactive_tools_panel_stopped")
        # The panel drops the entry locally; the server has to have stopped it too.
        self._assert_stopped(entry_point)
