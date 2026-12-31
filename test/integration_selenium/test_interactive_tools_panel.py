from collections.abc import Iterator
from contextlib import contextmanager

from galaxy_test.selenium.framework import selenium_test
from ._base_interactive_tools import BaseInteractiveToolsSeleniumIntegration
from ._base_sse import BaseSSESeleniumIntegration


class BaseInteractiveToolsPanelSeleniumIntegration(BaseInteractiveToolsSeleniumIntegration):
    @contextmanager
    def _live_update(self) -> Iterator[None]:
        """A live update of the open panel; enter with the panel showing what it should."""
        # The panel fetches the active tools once more after its launch list loads. Let that
        # request go out first, or it could deliver the change in place of a live update.
        self.components.interactive_tools.panel.tool(tool_id="interactivetool_simple").wait_for_visible()
        with super()._live_update():
            yield


class TestInteractiveToolsPanelLiveUpdatesSeleniumIntegration(BaseInteractiveToolsPanelSeleniumIntegration):
    """The open panel following new and changed tools; the client hears of them by polling."""

    @selenium_test
    def test_interactive_tools_panel_shows_second_tool(self):
        first = self._create_active_entry_point()

        self.home()
        self.interactive_tools_panel_open()
        self.interactive_tools_panel_wait_for_running(first.name)

        with self._live_update():
            second = self._create_active_entry_point()
            self.interactive_tools_panel_wait_for_running(second.name)
            self.interactive_tools_panel_wait_for_running(first.name)
        self.screenshot("interactive_tools_panel_two_tools")

    @selenium_test
    def test_interactive_tools_panel_starting_then_running(self):
        entry_point = self._create_it_job_with_entry_point()

        self.home()
        self.interactive_tools_panel_open()
        active_tool = self.interactive_tools_panel_active_tool(entry_point.name)
        active_tool.starting.wait_for_visible()
        assert "Starting" in active_tool.wait_for_text()
        # There is nowhere to go until the tool's port is routed.
        active_tool.open_in_new_tab.assert_absent()
        self.screenshot("interactive_tools_panel_starting")

        with self._live_update():
            self._configure_entry_points(entry_point)
            self.interactive_tools_panel_wait_for_running(entry_point.name)
            active_tool.open_in_new_tab.wait_for_visible()


class TestInteractiveToolsPanelSeleniumIntegration(BaseInteractiveToolsPanelSeleniumIntegration):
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

    @selenium_test
    def test_interactive_tools_panel_drops_tool_stopped_elsewhere(self):
        stopped, kept = (self._create_active_entry_point() for _ in range(2))

        self.home()
        self.interactive_tools_panel_open()
        self.interactive_tools_panel_wait_for_running(stopped.name)
        self.interactive_tools_panel_wait_for_running(kept.name)

        with self._live_update():
            self._stop_entry_point(stopped)
            self.interactive_tools_panel_active_tool(stopped.name).wait_for_absent(wait_type=self.wait_types.GIE_SPAWN)
            self.interactive_tools_panel_wait_for_running(kept.name)

    @selenium_test
    def test_interactive_tools_panel_stop_ends_sibling_entry_point(self):
        # One job with two entry points, as a tool that serves two applications has.
        stopped = self._create_it_job_with_entry_point()
        sibling = self._create_sibling_entry_point(stopped)
        self._configure_entry_points(stopped)

        self.home()
        self.interactive_tools_panel_open()
        for entry_point in (stopped, sibling):
            self.interactive_tools_panel_wait_for_running(entry_point.name)
            active_tool = self.interactive_tools_panel_active_tool(entry_point.name)
            new_tab_url = active_tool.open_in_new_tab.wait_for_visible().get_attribute("href")
            self._assert_entry_point_address(new_tab_url, entry_point)
        self.screenshot("interactive_tools_panel_two_entry_points")

        with self._live_update():
            self.interactive_tools_panel_stop_tool(stopped.name)
            # Stopping an entry point stops its job, which the sibling belongs to; the panel hears of that by polling.
            self.interactive_tools_panel_active_tool(sibling.name).wait_for_absent(wait_type=self.wait_types.GIE_SPAWN)
        self._assert_stopped(stopped)
        self._assert_stopped(sibling)

    @selenium_test
    def test_interactive_tools_activity_counts_tools(self):
        self.home()
        self.interactive_tools_activity_wait_for_count(0)

        running = self._create_active_entry_point()
        self.interactive_tools_activity_wait_for_count(1)
        # A tool counts as soon as it is starting.
        self._create_it_job_with_entry_point()
        self.interactive_tools_activity_wait_for_count(2)
        self.screenshot("interactive_tools_activity_count")

        self.interactive_tools_panel_open()
        self.interactive_tools_panel_stop_tool(running.name)
        self.interactive_tools_activity_wait_for_count(1)

    @selenium_test
    def test_interactive_tool_opens_from_panel(self):
        entry_point = self._create_active_entry_point()

        self.home()
        self.interactive_tools_panel_open()
        self.interactive_tools_panel_wait_for_running(entry_point.name)

        # The helper waits for the frame to show the address of the tool's new tab link.
        frame_url = self.interactive_tools_panel_open_tool(entry_point.name)
        self._assert_entry_point_address(frame_url, entry_point)
        assert f"/interactivetool_entry_points/{entry_point.id}/display" in self.current_url
        self.screenshot("interactive_tool_frame")

    @selenium_test
    def test_interactive_tools_panel_launch_list(self):
        self.home()
        self.interactive_tools_panel_open()
        panel = self.components.interactive_tools.panel
        simple = panel.tool(tool_id="interactivetool_simple")
        two_entry_points = panel.tool(tool_id="interactivetool_two_entry_points")
        simple.wait_for_visible()
        two_entry_points.wait_for_visible()
        self.screenshot("interactive_tools_panel_launch_list")

        panel.search.wait_for_and_send_keys("two_entry")
        simple.wait_for_absent()
        two_entry_points.wait_for_visible()

        panel.search.wait_for_and_clear_and_send_keys("no such interactive tool")
        panel.no_matching_tools.wait_for_visible()
        two_entry_points.assert_absent()

        panel.search.wait_for_and_clear_and_send_keys("interactivetool_simple")
        simple.wait_for_and_click()
        self.components.tool_form.execute.wait_for_visible()
        assert "tool_id=interactivetool_simple" in self.current_url


class TestInteractiveToolsPanelSSESeleniumIntegration(
    BaseSSESeleniumIntegration, TestInteractiveToolsPanelLiveUpdatesSeleniumIntegration
):
    """The live update tests again with polling off, checking that a pushed event came with each change."""

    @contextmanager
    def _live_update(self) -> Iterator[None]:
        with super()._live_update():
            self._wait_for_sse_connected()
            baseline_ts = self._last_sse_event_ts()
            yield
            self._wait_for_sse_event_after(baseline_ts)
