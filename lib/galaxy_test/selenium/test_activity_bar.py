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
