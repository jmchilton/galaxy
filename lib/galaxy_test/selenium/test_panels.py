from galaxy.selenium.keys import Key
from .framework import (
    selenium_test,
    SeleniumTestCase,
)


class TestPanels(SeleniumTestCase):
    ensure_registered = True

    @selenium_test
    def test_collapse_and_expand_history_panel(self):
        self.home()
        panels = self.components._
        history_panel = self.components.history_panel._
        history_panel.wait_for_visible()
        history_name = self.history_panel_name()
        panels.history_panel_expand.assert_absent()

        # FlexPanel renders the collapse button right after the drag handle, with no width until it has focus
        self.press(Key.TAB, element=panels.right_panel_drag.wait_for_visible())
        panels.right_panel_collapse.wait_for_and_click()
        history_panel.wait_for_absent_or_hidden()
        panels.history_panel_expand.wait_for_visible()
        self.wait_for_loading_messages_to_clear()
        self.screenshot("history_panel_collapsed")

        panels.history_panel_expand.wait_for_and_click()
        history_panel.wait_for_visible()
        panels.history_panel_expand.wait_for_absent_or_hidden()
        assert self.history_panel_name() == history_name
