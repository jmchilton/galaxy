from galaxy.schema.fetch_data import (
    CreateDataLandingPayload,
    DataLandingRequestState,
)
from galaxy_test.base.constants import UNAVAILABLE_URL
from .framework import (
    managed_history,
    selenium_test,
    SeleniumTestCase,
    UsesFetchFailureAssertions,
)


def _url_item(name: str, url: str) -> dict:
    return {"src": "url", "url": url, "name": name, "ext": "txt", "deferred": False}


def _request_state(*items: dict) -> DataLandingRequestState:
    return DataLandingRequestState(targets=[{"destination": {"type": "hdas"}, "items": list(items)}])


class TestDataLanding(SeleniumTestCase, UsesFetchFailureAssertions):
    ensure_registered = True

    @selenium_test
    @managed_history
    def test_edited_fetch_grid_cells_reach_request(self):
        self._go_to_data_landing(
            _url_item("original.txt", self.dataset_populator.base64_url_for_string("original content\n"))
        )
        data_landing = self.components.data_landing
        for column, text in [
            ("name", "edited.txt"),
            ("url", self.dataset_populator.base64_url_for_string("edited content\n")),
        ]:
            self.ag_grid_edit_cell(data_landing, column, 2, text, clear=True)
        self.screenshot("data_landing_fetch_grid_edited")
        self._import_and_assert_dataset("edited.txt", "edited content\n")

    @selenium_test
    @managed_history
    def test_private_landing_claimed_with_client_secret(self):
        landing = self.dataset_populator.create_data_landing(
            CreateDataLandingPayload(
                request_state=_request_state(
                    _url_item("private.txt", self.dataset_populator.base64_url_for_string("private content\n"))
                ),
                public=False,
                client_secret="foobar",
            )
        )
        self.go_to_tool_landing(str(landing.uuid), public="false", client_secret="foobar")
        self._import_and_assert_dataset("private.txt", "private content\n")

    @selenium_test
    @managed_history
    def test_failed_download_reported(self):
        self._go_to_data_landing(
            _url_item("good.txt", self.dataset_populator.base64_url_for_string("content\n")),
            _url_item("unavailable.txt", UNAVAILABLE_URL),
            {"name": "folder", "elements": [_url_item("nested.txt", UNAVAILABLE_URL)]},
        )
        data_landing = self.components.data_landing
        data_landing.execute.wait_for_and_click()
        # Galaxy only creates the nested dataset while the job runs, and doesn't keep its name.
        self.assert_fetch_failures({2: "unavailable.txt", 4: "Unnamed dataset"}, partly_imported=True)
        data_landing.success.assert_absent()
        # Importing again would duplicate the good dataset.
        data_landing.execute_disabled.wait_for_visible()
        self.clear_tooltips()  # the button's tooltip covers part of the message
        self.screenshot("data_landing_failed_download")

    @selenium_test
    @managed_history
    def test_failed_download_corrected_and_imported(self):
        self._go_to_data_landing(_url_item("original.txt", UNAVAILABLE_URL))
        data_landing = self.components.data_landing
        self.ag_grid_edit_cell(data_landing, "name", 2, "edited.txt", clear=True)
        data_landing.execute.wait_for_and_click()
        self.assert_fetch_failures({1: "edited.txt"}, partly_imported=False)
        self.clear_tooltips()  # the button's tooltip covers part of the message
        self.screenshot("data_landing_all_downloads_failed")
        # Import takes the corrected link even if its cell is still open, and without a space that was pasted with it.
        corrected_url = self.dataset_populator.base64_url_for_string("content\n")
        self.ag_grid_edit_cell(data_landing, "url", 2, f" {corrected_url}", clear=True, press_enter=False)
        # The name that was typed in before the failed import is still there.
        self._import_and_assert_dataset("edited.txt", "content\n", hid=2)

    def _go_to_data_landing(self, *items: dict):
        payload = CreateDataLandingPayload(request_state=_request_state(*items), public=True)
        landing = self.dataset_populator.create_data_landing(payload)
        self.go_to_tool_landing(str(landing.uuid))

    def _import_and_assert_dataset(self, name: str, content: str, hid: int = 1):
        data_landing = self.components.data_landing
        data_landing.execute.wait_for_and_click()
        data_landing.success.wait_for_visible(wait_type=self.wait_types.JOB_COMPLETION)
        self.history_panel_wait_for_hid_ok(hid)
        history_id = self.current_history_id()
        # The history isn't ok if an earlier import into it failed.
        details = self.dataset_populator.get_history_dataset_details(history_id, hid=hid, assert_ok=False)
        assert details["name"] == name, details["name"]
        dataset_content = self.dataset_populator.get_history_dataset_content(history_id, hid=hid, assert_ok=False)
        assert dataset_content == content, dataset_content
