from .framework import (
    selenium_test,
    SeleniumTestCase,
)


class TestActivityBar(SeleniumTestCase):
    ensure_registered = True

    @selenium_test
    def test_hide_and_show_activity(self):
        self._home_and_wait_for_user_bar()
        activity_bar = self.components.activity_bar
        libraries = activity_bar.item(id="libraries")
        libraries.wait_for_visible()

        self.activity_bar_hide("libraries")
        self.screenshot("activity_bar_libraries_hidden")

        self._home_and_wait_for_user_bar()
        libraries.wait_for_absent_or_hidden()

        self.activity_bar_show("libraries")
        libraries.wait_for_visible()

    @selenium_test
    def test_show_activity_hidden_by_default(self):
        self._home_and_wait_for_user_bar()
        activity_bar = self.components.activity_bar
        activity_bar.item(id="libraries").wait_for_visible()
        activity_bar.item(id="rules").assert_absent()

        self.activity_bar_show("rules")
        activity_bar.item(id="rules").wait_for_and_click()
        self.wait_for_path("rules")
        activity_bar.active_item(id="rules").wait_for_visible()
        self.screenshot("activity_bar_rules_shown_and_active")

    def _home_and_wait_for_user_bar(self):
        self.home()
        # The bar shows its defaults until the user's own bar loads.
        self.wait_for_logged_in()
        self.components.activity_bar.more.wait_for_visible()
