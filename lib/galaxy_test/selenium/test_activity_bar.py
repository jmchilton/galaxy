from .framework import (
    selenium_test,
    SeleniumTestCase,
)


class TestActivityBar(SeleniumTestCase):
    ensure_registered = True

    @selenium_test
    def test_hide_and_show_activity(self):
        self.home()
        # The bar shows its defaults until the user's own bar loads.
        self.wait_for_logged_in()
        activity_bar = self.components.activity_bar
        libraries = self.components.libraries.activity
        libraries.wait_for_visible()

        activity_bar.more.wait_for_and_click()
        activity_bar.settings.hide(id="libraries").wait_for_and_click()
        libraries.wait_for_absent_or_hidden()
        self.screenshot("activity_bar_libraries_hidden")

        self.home()
        self.wait_for_logged_in()
        libraries.wait_for_absent_or_hidden()

        activity_bar.more.wait_for_and_click()
        activity_bar.settings.show(id="libraries").wait_for_and_click()
        libraries.wait_for_visible()
