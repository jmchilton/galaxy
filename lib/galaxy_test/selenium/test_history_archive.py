from .framework import (
    selenium_test,
    SeleniumTestCase,
)


class TestHistoryArchive(SeleniumTestCase):
    ensure_registered = True

    @selenium_test
    def test_archive_current_history(self):
        name = self._get_random_name(prefix="archive")
        self.history_panel_create_new_with_name(name)
        history_id = self.current_history_id()
        self.history_panel_archive(screenshot_name="history_archive_wizard")
        self.screenshot("history_archive_archived")
        assert self.api_get(f"histories/{history_id}")["archived"]
        self.navigate_to_histories_page()
        archived_card = self.components.histories.history_card.selector(history_id=history_id)
        archived_card.assert_absent_or_hidden()
        self.navigate_to_archived_histories()
        assert archived_card.title.wait_for_text() == name
        self.screenshot("histories_archived_list")
