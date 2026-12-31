from galaxy_test.selenium.framework import (
    managed_history,
    selenium_test,
)
from ._base_interactive_tools import (
    BaseInteractiveToolsSeleniumIntegration,
    EntryPointHandle,
)

# An interactive test tool that needs no container: it writes its output and sleeps.
SLEEPING_TOOL_ID = "interactivetool_output_and_sleep"


class TestInteractiveToolsLaunchSeleniumIntegration(BaseInteractiveToolsSeleniumIntegration):
    """An interactive tool launched from its tool form, and the card that follows it from there."""

    def _launch_sleeping_tool(self) -> EntryPointHandle:
        """Run the sleeping tool from the panel's launch list and its form, as a user would.

        Returns once the success page's card shows the tool Starting.
        """
        # ``managed_history`` cancels the job when the test ends, so nothing here has to stop it.
        self.home()
        self.interactive_tools_panel_open()
        self.components.interactive_tools.panel.tool(tool_id=SLEEPING_TOOL_ID).wait_for_and_click()
        # Long enough that the job is still running when the test stops it.
        self.tool_set_value("sleep_time", "300")
        self.tool_form_execute()
        # Galaxy creates the entry point when it prepares the job; the card hears of it by polling.
        self.components.interactive_tools.card.starting.wait_for_visible(wait_type=self.wait_types.JOB_COMPLETION)
        return self._launched_entry_point(SLEEPING_TOOL_ID)

    @selenium_test
    @managed_history
    def test_interactive_tool_launched_from_tool_form(self):
        entry_point = self._launch_sleeping_tool()
        card = self.components.interactive_tools.card
        assert "0 active" in card.counter.wait_for_text()
        card.open.assert_absent()
        self.interactive_tools_panel_active_tool(entry_point.name).starting.wait_for_visible()
        self.screenshot("interactive_tool_launched_starting")

        self._configure_entry_points(entry_point)
        card.active.wait_for_visible(wait_type=self.wait_types.GIE_SPAWN)
        assert "1 active" in card.counter.wait_for_text()
        assert entry_point.name in card.open.wait_for_text()
        self._assert_entry_point_address(card.open.wait_for_visible().get_attribute("href"), entry_point)
        self.screenshot("interactive_tool_launched_running")

        # The job's real output dataset is the running tool's; stopping it there ends the tool.
        item = self.history_panel_item_component(hid=1)
        item.stop_interactive_tool_button.wait_for_and_click()
        item.stop_interactive_tool_button.wait_for_absent()
        self.interactive_tools_panel_active_tool(entry_point.name).wait_for_absent()
        # The card reads the same list as the panel, so it has stopped offering the tool too.
        card.open.wait_for_absent()
        assert "0 active" in card.counter.wait_for_text()
        self._assert_stopped(entry_point)

    @selenium_test
    @managed_history
    def test_launched_interactive_tool_card_links_to_list(self):
        entry_point = self._launch_sleeping_tool()
        self.components.interactive_tools.card.all_interactive_tools.wait_for_and_click()
        tools = self.components.interactive_tools.list
        assert entry_point.name in tools.link(id=entry_point.id).wait_for_text()
        tools.starting(id=entry_point.id).wait_for_visible()
