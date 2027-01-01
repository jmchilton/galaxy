from galaxy.selenium.keys import Key
from galaxy_test.base.decorators import requires_new_history
from galaxy_test.base.workflow_fixtures import WORKFLOW_SIMPLE_CAT_TWICE
from .framework import (
    selenium_test,
    SeleniumTestCase,
)


class TestActivityBar(SeleniumTestCase):
    ensure_registered = True

    @selenium_test
    def test_hide_and_show_activity(self):
        self.home_and_wait_for_user()
        activity_bar = self.components.activity_bar
        libraries = activity_bar.item(id="libraries")
        libraries.wait_for_visible()

        self.activity_bar_hide("libraries")
        self.screenshot("activity_bar_libraries_hidden")

        self.home_and_wait_for_user()
        libraries.wait_for_absent_or_hidden()

        self.activity_bar_show("libraries")
        libraries.wait_for_visible()

    @selenium_test
    def test_show_activity_hidden_by_default(self):
        self.home_and_wait_for_user()
        activity_bar = self.components.activity_bar
        activity_bar.item(id="libraries").wait_for_visible()
        activity_bar.item(id="rules").assert_absent()

        self.activity_bar_show("rules")
        activity_bar.item(id="rules").wait_for_and_click()
        self.wait_for_path("rules")
        activity_bar.active_item(id="rules").wait_for_visible()
        self.screenshot("activity_bar_rules_shown_and_active")

    @selenium_test
    def test_open_activity_from_more_panel(self):
        self.home_and_wait_for_user()
        activity_bar = self.components.activity_bar
        self.activity_bar_open_more()
        self.screenshot("activity_bar_more_panel")

        # an activity with a route opens in the center, and the bar stays as it was
        activity_bar.more_panel.open_activity(id="rules").wait_for_and_click()
        self.wait_for_path("rules")
        activity_bar.more_panel._.wait_for_visible()
        activity_bar.item(id="rules").assert_absent()

        # an activity with a panel takes over the side panel
        activity_bar.more_panel.open_activity(id="visualizations").wait_for_and_click()
        activity_bar.active_item(id="visualizations").wait_for_visible()
        activity_bar.more_panel._.wait_for_absent_or_hidden()
        activity_bar.panel_for(id="visualizations").wait_for_visible()
        self.components.visualization.show_all_button.wait_for_visible()
        self.wait_for_loading_messages_to_clear()
        self.screenshot("activity_bar_visualizations_panel")

    @selenium_test
    def test_search_more_panel(self):
        self.home_and_wait_for_user()
        more_panel = self.components.activity_bar.more_panel
        self.activity_bar_open_more()
        all_ids = self.activity_bar_more_listed_ids()
        assert "libraries" in all_ids and "rules" in all_ids

        more_panel.search.wait_for_and_send_keys("Librar")
        self._wait_for_listed_ids(["libraries"], "the title match")
        self.screenshot("activity_bar_more_search_match")
        more_panel.clear_search.wait_for_and_click()
        # every activity is back, in order; the list may also have gained one the user was found allowed to use
        self._wait_on(
            lambda: [i for i in self.activity_bar_more_listed_ids() if i in all_ids] == all_ids,
            "the More panel to list every activity once the search is cleared",
        )

        # "advanced import" is in the description of Rule-based Data Import, not its title
        more_panel.search.wait_for_and_send_keys("advanced import")
        self._wait_for_listed_ids(["rules"], "the description match")

        more_panel.search.wait_for_and_send_keys(" zzz")
        more_panel.no_matches.wait_for_visible()
        assert self.activity_bar_more_listed_ids() == []
        self.screenshot("activity_bar_more_no_matches")

    @selenium_test
    def test_reset_restores_default_activities(self):
        self.home_and_wait_for_user()
        activity_bar = self.components.activity_bar
        libraries = activity_bar.item(id="libraries")
        rules = activity_bar.item(id="rules")
        self.activity_bar_hide("libraries")
        self.activity_bar_show("rules")

        self.activity_bar_click_reset()
        self.screenshot("activity_bar_reset_confirm")
        confirm_dialog = self.components.confirm_dialog
        confirm_dialog.cancel_button.wait_for_and_click()
        confirm_dialog._.wait_for_absent_or_hidden()
        libraries.assert_absent_or_hidden()
        rules.wait_for_visible()

        self.activity_bar_reset()
        libraries.wait_for_visible()
        rules.wait_for_absent_or_hidden()

    @selenium_test
    def test_bar_is_saved_per_user(self):
        # The test logs its first user back in, so it registers that user itself: the
        # user the class starts with may be a configured account with its own password.
        self.logout()
        email = self._get_random_email()
        self.register(email)
        self.home_and_wait_for_user()
        libraries = self.components.activity_bar.item(id="libraries")
        self.activity_bar_hide("libraries")

        self.logout()
        self.register()
        self.home_and_wait_for_user()
        libraries.wait_for_visible()
        self._wait_for_more_panel_to_list_as_shown("libraries")

        self.logout()
        self.submit_login(email)
        self.home_and_wait_for_user()
        libraries.wait_for_absent_or_hidden()
        self._wait_for_more_panel_to_list_as_hidden("libraries")

    @selenium_test
    def test_toggle_and_close_side_panel(self):
        self.home_and_wait_for_user()
        activity_bar = self.components.activity_bar
        toolbox = self.components._.toolbox_panel
        toolbox.wait_for_visible()
        activity_bar.active_item(id="tools").wait_for_visible()

        activity_bar.item(id="tools").wait_for_and_click()
        activity_bar.panel.wait_for_absent_or_hidden()
        activity_bar.active_item(id="tools").assert_absent()
        activity_bar.item(id="tools").wait_for_and_click()
        toolbox.wait_for_visible()

        activity_bar.item(id="visualizations").wait_for_and_click()
        activity_bar.active_item(id="visualizations").wait_for_visible()
        toolbox.wait_for_absent_or_hidden()
        activity_bar.panel_for(id="visualizations").wait_for_visible()
        self.components.visualization.show_all_button.wait_for_visible()

        # the open panel is the user's, so a reload brings it back
        self.home_and_wait_for_user()
        activity_bar.panel_for(id="visualizations").wait_for_visible()
        activity_bar.active_item(id="visualizations").wait_for_visible()

        activity_bar.close_panel.wait_for_and_click()
        activity_bar.panel.wait_for_absent_or_hidden()
        activity_bar.active_item(id="visualizations").assert_absent()
        self.screenshot("activity_bar_side_panel_closed")

        self.home_and_wait_for_user()
        activity_bar.panel.wait_for_absent_or_hidden()
        activity_bar.close_panel.wait_for_absent_or_hidden()

    @selenium_test
    def test_workflow_editor_bar_is_separate(self):
        self.home_and_wait_for_user()
        activity_bar = self.components.activity_bar
        self.activity_bar_hide("libraries")

        name = self._get_random_name()
        self.workflow_populator.upload_yaml_workflow(WORKFLOW_SIMPLE_CAT_TWICE, name=name)
        self.workflow_index_open_with_name(name)
        changes = activity_bar.item(id="workflow-undo-redo")
        changes.wait_for_visible()
        self.activity_bar_open_more()
        editor_ids = self.activity_bar_more_listed_ids()
        assert "workflow-undo-redo" in editor_ids and "libraries" not in editor_ids
        self.screenshot("activity_bar_workflow_editor_options")
        self.activity_bar_hide("workflow-undo-redo")

        # the editor closes its Options panel when its activities change; the reset opens it again
        self.activity_bar_reset()
        changes.wait_for_visible()

        # resetting the editor's bar left the analysis bar alone
        self.home_and_wait_for_user()
        activity_bar.item(id="tools").wait_for_visible()
        activity_bar.item(id="libraries").wait_for_absent_or_hidden()
        self._wait_for_more_panel_to_list_as_hidden("libraries")

    @selenium_test
    def test_activity_with_panel_and_page(self):
        self.home_and_wait_for_user()
        activity_bar = self.components.activity_bar
        multiview = activity_bar.item(id="multiview")
        multiview.wait_for_and_click()
        self.wait_for_path("histories/view_multiple")
        activity_bar.active_item(id="multiview").wait_for_visible()
        self._wait_for_multiview_panel()
        self.wait_for_loading_messages_to_clear()
        self.screenshot("activity_bar_multiview_panel_and_page")

        # away from its page, a click brings the page back and keeps the panel open
        self.components.masthead.help.wait_for_and_click()
        self.wait_for_path("about")
        self._wait_for_multiview_panel()
        multiview.wait_for_and_click()
        self.wait_for_path("histories/view_multiple")
        self._wait_for_multiview_panel()

        # on its page, a click closes the panel and leaves the page
        multiview.wait_for_and_click()
        activity_bar.panel.wait_for_absent_or_hidden()
        self.wait_for_path("histories/view_multiple")

    @selenium_test
    @requires_new_history
    def test_history_graphs_panel(self):
        chosen_id, other_id = (self.dataset_populator.new_history(self._get_random_name()) for _ in range(2))
        self.home_and_wait_for_user()
        activity_bar = self.components.activity_bar
        panel = activity_bar.history_graphs_panel
        activity_bar.item(id="historygraph").wait_for_and_click()
        activity_bar.active_item(id="historygraph").wait_for_visible()
        activity_bar.panel_for(id="historygraph").wait_for_visible()
        panel.history_card(history_id=chosen_id).wait_for_visible()
        panel.history_card(history_id=other_id).wait_for_visible()
        # no graph is open yet, so no card is marked, not even the current history's
        panel.any_current_history_card.assert_absent()
        self.screenshot("activity_bar_history_graphs_panel")

        panel.history_card(history_id=chosen_id).wait_for_and_click()
        self.wait_for_path(f"histories/{chosen_id}/graph")
        panel.current_history_card(history_id=chosen_id).wait_for_visible()
        panel.current_history_card(history_id=other_id).assert_absent()
        activity_bar.active_item(id="historygraph").wait_for_visible()
        self.wait_for_loading_messages_to_clear()
        self.screenshot("activity_bar_history_graph_chosen")

    @selenium_test
    def test_keyboard_activation(self):
        self.home_and_wait_for_user()
        activity_bar = self.components.activity_bar
        toolbox = self.components._.toolbox_panel
        toolbox.wait_for_visible()

        # Enter on an activity with a panel toggles the panel
        self.press(Key.ENTER, element=activity_bar.item(id="tools").wait_for_visible())
        activity_bar.panel.wait_for_absent_or_hidden()
        activity_bar.active_item(id="tools").assert_absent()
        self.press(Key.ENTER, element=activity_bar.item(id="tools").wait_for_visible())
        toolbox.wait_for_visible()

        # Enter on an activity with a page opens the page
        self.press(Key.ENTER, element=activity_bar.item(id="libraries").wait_for_visible())
        self.wait_for_path("libraries")
        activity_bar.active_item(id="libraries").wait_for_visible()
        self.components.libraries._.wait_for_visible()
        self.screenshot("activity_bar_libraries_opened_with_keyboard")

    def _wait_for_more_panel_to_list_as_shown(self, activity_id: str):
        self.activity_bar_open_more()
        # the row of an activity that is on the bar offers to hide it
        self.components.activity_bar.more_panel.hide(id=activity_id).wait_for_visible()

    def _wait_for_more_panel_to_list_as_hidden(self, activity_id: str):
        self.activity_bar_open_more()
        # the row of an activity that is off the bar offers to show it
        self.components.activity_bar.more_panel.show(id=activity_id).wait_for_visible()

    def _wait_for_multiview_panel(self):
        self.components.activity_bar.panel_for(id="multiview").wait_for_visible()
        # the user's one history, in the list only this panel renders
        self.components.histories.multiview.history_cards.wait_for_visible()

    def _wait_for_listed_ids(self, ids: list[str], description: str):
        self._wait_on(lambda: self.activity_bar_more_listed_ids() == ids, f"the More panel to list {description}")


class TestAnonymousActivityBar(SeleniumTestCase):
    @selenium_test
    def test_anonymous_bar(self):
        self.home()
        activity_bar = self.components.activity_bar
        # Until Galaxy knows nobody is logged in, the bar shows every default activity.
        self.components.masthead.logged_out_only.wait_for_visible()
        for activity_id in ["upload", "tools", "workflows", "visualizations", "histories", "pages"]:
            activity_bar.item(id=activity_id).wait_for_visible()
        logged_in_only = ["libraries", "invocation", "historygraph", "multiview", "datasets", "recent-downloads"]
        for activity_id in logged_in_only:
            activity_bar.item(id=activity_id).assert_absent()
        activity_bar.more.assert_absent()
        activity_bar.item(id="admin").assert_absent()
        self.screenshot("activity_bar_anonymous")

        self.register()
        self.home_and_wait_for_user()
        for activity_id in logged_in_only:
            activity_bar.item(id=activity_id).wait_for_visible()
        activity_bar.item(id="admin").assert_absent()
