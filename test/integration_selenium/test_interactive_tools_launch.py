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
    """Ways to launch an interactive tool, other than the panel's list of them.

    A tool launched from its tool form and the card that follows it from there, and the tools
    a dataset's Explore tab offers to open it with.
    """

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

    @selenium_test
    @managed_history
    def test_dataset_explore_tab_lists_interactive_tools(self):
        history_id = self.current_history_id()
        explored = self.dataset_populator.new_dataset(history_id, content="1\t2\n", file_type="tabular", wait=True)
        # A newer dataset, hid 2, for the form to pass over.
        self.dataset_populator.new_dataset(history_id, content="1\t2\n", file_type="tabular", wait=True)

        self.get(f"datasets/{explored['id']}/preview")
        self.components.dataset_view.explore_tab.wait_for_and_click()
        explore = self.components.dataset_view.explore
        tabular_input = explore.direct_item(tool_id="interactivetool_tabular_input")
        any_input = explore.generic_item(tool_id="interactivetool_any_input")
        tabular_input.wait_for_visible()
        # A tool that takes no dataset has nothing to explore this one with.
        explore.item(tool_id="interactivetool_simple").assert_absent()
        # Tools that take any datatype wait in a group that starts collapsed.
        any_input.assert_absent_or_hidden()
        explore.generic_toggle.wait_for_and_click()
        any_input.wait_for_visible()
        self.screenshot("dataset_explore_tab")

        explore.search.wait_for_and_send_keys("no such interactive tool")
        explore.no_match.wait_for_visible()
        explore.search.wait_for_and_clear_and_send_keys("tabular_input")
        # The last search left no rows at all, so wait for rows to be back before one of them can be missed.
        tabular_input.wait_for_visible()
        # The search is delayed, and the emptied field shows every tool until it lands.
        any_input.wait_for_absent()

        tabular_input.wait_for_and_click()
        self.components.tool_form.execute.wait_for_visible()
        assert "tool_id=interactivetool_tabular_input" in self.current_url
        # Left alone, the form would offer the newest dataset, hid 2.
        selected = self.components.tool_form.parameter_data_select_value(parameter="infile")
        assert selected.wait_for_text().startswith("1:")
