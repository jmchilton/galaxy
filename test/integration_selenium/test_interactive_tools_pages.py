from galaxy_test.selenium.framework import selenium_test
from ._base_interactive_tools import BaseInteractiveToolsSeleniumIntegration


class TestInteractiveToolsPagesSeleniumIntegration(BaseInteractiveToolsSeleniumIntegration):
    """The center panel's pages for interactive tools, and the command palette's way to them.

    The list of active tools, one tool's display, and the palette's interactive tools scope.
    """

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

    @selenium_test
    def test_interactive_tools_list_starting_then_running(self):
        entry_point = self._create_it_job_with_entry_point()
        running = self._create_active_entry_point()

        # By its address this time, with no side panel beside it.
        self.get("interactivetool_entry_points/list")
        tools = self.components.interactive_tools.list
        assert "Starting" in tools.starting(id=entry_point.id).wait_for_text()
        tools.running(id=running.id).wait_for_visible()
        # There is nowhere to go until the tool's port is routed.
        tools.open_in_new_tab(id=entry_point.id).assert_absent()
        self.screenshot("interactive_tools_list_starting")

        # The search reads the status too.
        tools.search.wait_for_and_send_keys("Starting")
        tools.link(id=running.id).wait_for_absent()
        tools.link(id=entry_point.id).wait_for_visible()
        tools.search.wait_for_and_clear_and_send_keys("selenium entry")
        tools.link(id=running.id).wait_for_visible()

        with self._live_update():
            self._configure_entry_points(entry_point)
            tools.running(id=entry_point.id).wait_for_visible(wait_type=self.wait_types.GIE_SPAWN)
            new_tab_url = tools.open_in_new_tab(id=entry_point.id).wait_for_visible().get_attribute("href")
        self._assert_entry_point_address(new_tab_url, entry_point)

    @selenium_test
    def test_interactive_tool_display_starting_then_running(self):
        entry_point = self._create_it_job_with_entry_point()

        self.get(f"interactivetool_entry_points/{entry_point.id}/display")
        frame = self.components.interactive_tools.frame
        # The tool is found but has no address to frame yet.
        frame.starting.wait_for_visible()
        frame._.assert_absent()

        with self._live_update():
            self._configure_entry_points(entry_point)
            frame_url = frame._.wait_for_visible(wait_type=self.wait_types.GIE_SPAWN).get_attribute("src")
        self._assert_entry_point_address(frame_url, entry_point)

    @selenium_test
    def test_interactive_tool_display_of_tool_stopped_from_panel(self):
        entry_point = self._create_active_entry_point()

        self.home()
        self.interactive_tools_panel_open()
        self.interactive_tools_panel_wait_for_running(entry_point.name)
        self.interactive_tools_panel_open_tool(entry_point.name)

        self.interactive_tools_panel_stop_tool(entry_point.name)
        # The stopped tool's server is going away; its page must not keep it framed.
        self.components.interactive_tools.frame._.wait_for_absent()
        self._assert_stopped(entry_point)

    @selenium_test
    def test_command_palette_lists_interactive_tools(self):
        entry_point = self._create_active_entry_point()

        self.home()
        self.command_palette_open()
        self.command_palette_type("it:")
        assert self.command_palette_badge_text() == "Interactive tools"
        palette = self.components.command_palette
        self.command_palette_wait_for_option(entry_point.name)
        palette.section(section="interactiveTools:running").wait_for_visible()
        palette.section(section="interactiveTools:available").wait_for_visible()
        self.screenshot("interactive_tools_command_palette")

        # The Available section shows only its first few tools, so search the scope for the one to find.
        self.command_palette_type("simple")
        self.command_palette_wait_for_option("interactivetool_simple")
        palette.section(section="interactiveTools:running").wait_for_absent()
        # Escape empties the query and keeps the scope.
        self.send_escape()
        self.command_palette_wait_for_input_value("")
        assert self.command_palette_badge_text() == "Interactive tools"

        self.command_palette_click_option(entry_point.name)
        frame_url = self.components.interactive_tools.frame._.wait_for_visible().get_attribute("src")
        self._assert_entry_point_address(frame_url, entry_point)
        assert f"/interactivetool_entry_points/{entry_point.id}/display" in self.current_url
