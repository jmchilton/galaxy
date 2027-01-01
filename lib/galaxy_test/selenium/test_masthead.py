from .framework import (
    selenium_test,
    SeleniumTestCase,
)


class TestMasthead(SeleniumTestCase):
    @selenium_test
    def test_logged_out_and_home_logo(self):
        self.get("about")
        masthead = self.components.masthead
        assert masthead.login_masthead_button.wait_for_text() == "Login"
        assert masthead.register_masthead_button.wait_for_text() == "Register"
        masthead.user.assert_absent()
        self.wait_for_loading_messages_to_clear()
        self.screenshot("masthead_logged_out")
        masthead.home.wait_for_and_click()
        self.wait_for_path("")
        # the page has to render before the accessibility check that ends every test
        self.wait_for_masthead()

    @selenium_test
    def test_logged_in(self):
        email = self._get_random_email()
        self.register(email)
        self.home()
        masthead = self.components.masthead
        assert email.split("@")[0] in masthead.user.wait_for_text()
        masthead.login_masthead_button.assert_absent()
        masthead.register_masthead_button.assert_absent()
        self.wait_for_loading_messages_to_clear()
        masthead.user.wait_for_and_click()
        masthead.logout.wait_for_visible()
        self.screenshot("masthead_user_menu")
        masthead.preferences.wait_for_and_click()
        self.wait_for_path("user")

    @selenium_test
    def test_help_opens_about(self):
        self.home()
        self.components.masthead.help.wait_for_and_click()
        self.wait_for_path("about")
        self.components.about._.wait_for_visible()
        self.wait_for_loading_messages_to_clear()
        self.screenshot("about_page")
