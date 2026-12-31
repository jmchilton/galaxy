from galaxy_test.selenium.framework import selenium_test
from ._base_interactive_tools import BaseInteractiveToolsSeleniumIntegration


class TestInteractiveToolsPanelSeleniumIntegration(BaseInteractiveToolsSeleniumIntegration):
    @selenium_test
    def test_interactive_tools_panel_running_and_stop(self):
        name = self._get_random_name(prefix="panel entry ")
        self._create_active_entry_point(name=name)

        self.home()
        self.interactive_tools_panel_open()
        self.interactive_tool_wait_running(name)
        assert "Running" in self.interactive_tools_panel_active_tool(name).wait_for_text()
        # The new tab link goes to the tool itself, whose host starts with the entry point's id.
        link = self.interactive_tools_panel_active_tool(name).open_in_new_tab.wait_for_visible()
        entry_point_id = self._running_entry_points()[name]["id"]
        assert f"//{entry_point_id}-" in link.get_attribute("href")
        self.screenshot("interactive_tools_panel_running")

        self.interactive_tool_stop(name)
        self.screenshot("interactive_tools_panel_stopped")
        # The panel drops the entry locally; check that the server won't list it again on the next refresh.
        assert name not in self._running_entry_points()

    @selenium_test
    def test_interactive_tools_panel_shows_second_tool(self):
        first, second = (self._get_random_name(prefix="panel entry ") for _ in range(2))
        self._create_active_entry_point(name=first)

        self.home()
        self.interactive_tools_panel_open()
        self.interactive_tool_wait_running(first)
        self._mark_page()

        self._create_active_entry_point(name=second)
        self.interactive_tool_wait_running(second)
        self.interactive_tool_wait_running(first)
        self._assert_page_not_reloaded()
        self.screenshot("interactive_tools_panel_two_tools")
