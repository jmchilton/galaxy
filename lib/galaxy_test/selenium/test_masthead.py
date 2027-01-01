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
