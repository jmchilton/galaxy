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

    @selenium_test
    def test_resize_left_panel_with_keyboard(self):
        self.home_and_wait_for_user()
        handle = self.components._.left_panel_drag
        initial_width = self._left_panel_width()

        self.press(Key.ARROW_RIGHT, element=handle.wait_for_visible())
        wider = self._wait_for_left_panel_width_to_change(initial_width)
        step = wider - initial_width
        assert step > 0
        self.press(Key.ARROW_RIGHT, element=handle.wait_for_visible())
        widest = self._wait_for_left_panel_width_to_change(wider)
        # every key press moves the edge by the same step
        assert self._same_width(widest - wider, step)
        self.screenshot("left_panel_widened_with_keyboard")
        self.press(Key.ARROW_LEFT, element=handle.wait_for_visible())
        self._wait_for_left_panel_width(wider)

        # the width is the user's, so a reload keeps it
        self.home_and_wait_for_user()
        self._wait_for_left_panel_width(wider)

    @selenium_test
    def test_hide_panels_and_masthead(self):
        about = self.components.about._
        masthead = self.components.masthead._
        activity_bar = self.components.activity_bar._
        history_panel = self.components._.right_panel

        # both together, as a window of the window manager is loaded
        self.get("about?hide_panels=true&hide_masthead=true")
        about.wait_for_visible()
        masthead.assert_absent()
        activity_bar.assert_absent()
        history_panel.assert_absent()
        self.wait_for_loading_messages_to_clear()
        self.screenshot("about_without_panels_and_masthead")

        self.get("about?hide_panels=true")
        about.wait_for_visible()
        masthead.wait_for_visible()
        activity_bar.assert_absent()
        history_panel.assert_absent()
        self.wait_for_loading_messages_to_clear()
        self.screenshot("about_without_panels")

        self.get("about?hide_masthead=true")
        about.wait_for_visible()
        activity_bar.wait_for_visible()
        history_panel.wait_for_visible()
        masthead.assert_absent()
        # the page has to render before the accessibility check that ends every test
        self.components.history_panel._.wait_for_visible()
        self.wait_for_loading_messages_to_clear()
        self.screenshot("about_without_masthead")

    def _left_panel_width(self) -> float:
        """The rendered width in pixels of the left panel, the Activity Bar's side panel."""
        width = self.components._.left_panel.wait_for_visible().value_of_css_property("width")
        return float(width.removesuffix("px"))

    @staticmethod
    def _same_width(width: float, other: float) -> bool:
        """Whether two rendered widths are equal; a browser may report one a fraction of a pixel off."""
        return abs(width - other) < 0.5

    def _wait_for_left_panel_width(self, expected: float) -> None:
        self._wait_on(
            lambda: self._same_width(self._left_panel_width(), expected),
            f"the left panel to be {expected}px wide",
            wait_type=self.wait_types.UX_TRANSITION,
        )

    def _wait_for_left_panel_width_to_change(self, previous: float) -> float:
        def changed_width() -> float | None:
            width = self._left_panel_width()
            return None if self._same_width(width, previous) else width

        width: float = self._wait_on(
            changed_width,
            f"the left panel's width to change from {previous}px",
            wait_type=self.wait_types.UX_TRANSITION,
        )
        return width
