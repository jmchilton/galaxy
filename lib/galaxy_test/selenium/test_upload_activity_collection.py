"""Tests for the upload activity panel's direct collection creation flow.

These tests verify that the upload activity UI creates dataset collections
directly via HdcaDataItemsTarget (destination: hdca) in a single
/api/tools/fetch request, rather than using the older two-step approach
of uploading individual datasets then creating a collection separately.
"""

import tempfile
from pathlib import Path

from .framework import (
    selenium_test,
    SeleniumTestCase,
    UsesHistoryItemAssertions,
)
from .upload_activity_helpers import UsesUploadActivity

BED_URLS = [
    "https://raw.githubusercontent.com/galaxyproject/galaxy/dev/test-data/1.bed",
    "https://raw.githubusercontent.com/galaxyproject/galaxy/dev/test-data/2.bed",
]


class TestUploadActivityCollection(SeleniumTestCase, UsesUploadActivity, UsesHistoryItemAssertions):
    """Tests for direct collection creation through the upload activity panel."""

    ensure_registered = True

    def _bed_urls(self) -> list[str]:
        return [
            self.test_http_server.get_url(remote_url=url, file_path=f"test-data/{url.rsplit('/', 1)[1]}")
            for url in BED_URLS
        ]

    def _navigate_to_upload_method(self, method_id):
        """Navigate to a specific upload method via the activity bar.

        Opens the activity settings panel, clicks the Upload activity
        to open its sidebar panel, then clicks the desired upload method
        which navigates to the upload method view via router.push().
        """
        self.home()
        # Wait for the activity bar to be fully synced before interacting.
        # The tools activity (#activity-tools) is rendered by the v-for loop
        # over synced activities, so its presence confirms sync() has completed.
        # Without this, clicking #activity-settings (hardcoded in the footer)
        # can race with sync() which resets toggledSideBar.
        self.components.tools.activity.wait_for_visible()
        # Open activity settings panel
        self.components.preferences.activity.wait_for_and_click()
        # Click the Upload activity in settings to open its sidebar panel
        self.components.upload_activity.activity.wait_for_and_click()
        # Wait for and click the specific upload method card in the sidebar
        self.components.upload_activity.method_card(method_id=method_id).wait_for_and_click()

    def _paste_urls_and_add(self, urls):
        """Paste URLs into the paste-links textarea and click Add URLs."""
        textarea = self.components.upload_activity.paste_textarea.wait_for_visible()
        textarea.send_keys("\n".join(urls))
        # Click the Add URLs button
        self.components.upload_activity.add_urls_button.wait_for_and_click()

    def _enable_collection_creation(self, name, collection_type="list"):
        """Enable collection creation toggle and set name/type."""
        # Click the "Create a collection" toggle checkbox
        self.components.upload_activity.collection_section.wait_for_and_click()

        # Wait for the collection config form to appear
        name_input = self.components.upload_activity.collection_name_input.wait_for_visible()
        name_input.clear()
        name_input.send_keys(name)

        # Set collection type if not default
        if collection_type != "list":
            self.components.upload_activity.collection_type_select.wait_for_visible()
            self.components.upload_activity.collection_type_select.select_by_value(collection_type)

    def _click_start_upload(self):
        """Click the Start button in the upload footer."""
        self.components.upload_activity.start_button.wait_for_and_click()

    @selenium_test
    def test_upload_activity_paste_links_as_list_collection(self):
        """Test creating a list collection directly from pasted URLs."""
        self._navigate_to_upload_method("paste-links")

        # Paste two URLs
        self._paste_urls_and_add(self._bed_urls())

        # Enable collection creation
        self._enable_collection_creation("Test List Collection")

        # Start the upload
        self._click_start_upload()

        # The direct HDCA creation should create a collection directly in history.
        # With direct collection creation (destination: hdca), only the collection
        # appears in history - no individual datasets are created.
        # The collection will be at HID 1 since it's created directly.
        self.history_panel_wait_for_hid_ok(1)

        # Verify the collection name
        self.assert_item_name(1, "Test List Collection")

    @selenium_test
    def test_upload_activity_paste_links_as_paired_collection(self):
        """Test creating a list:paired collection directly from pasted URLs."""
        self._navigate_to_upload_method("paste-links")

        # Paste two URLs (will be paired as forward/reverse)
        self._paste_urls_and_add(self._bed_urls())

        # Enable collection creation as list:paired
        self._enable_collection_creation("Test Paired Collection", collection_type="list:paired")
        self.screenshot("upload_list_paired_names")

        # Start the upload
        self._click_start_upload()

        # Collection should appear directly
        self.history_panel_wait_for_hid_ok(1)
        self.assert_item_name(1, "Test Paired Collection")

    @selenium_test
    def test_upload_activity_list_keeps_files_with_the_same_name(self):
        """Files with the same name are numbered in the form, and all of them end up in the list."""
        numbered_list_file = self.components.upload_activity.numbered_list_file
        uploader = self.upload_context("local-file")
        with tempfile.TemporaryDirectory() as directory:
            items = []
            for content in ["first\n", "second\n", "third\n"]:
                path = Path(directory) / content.strip() / "quant.sf"
                path.parent.mkdir()
                path.write_text(content)
                items.append(uploader.stage_local_file(str(path)))
            self._enable_collection_creation("Same Names")
            numbered_list_file(name="quant_2.sf").wait_for_visible()

            # A name typed by the user is used as it is, and frees the number
            items[1].set_name("treated.sf")
            numbered_list_file(name="quant_2.sf").wait_for_absent_or_hidden()
            numbered_list_file(name="quant_1.sf").wait_for_visible()
            self.screenshot("upload_list_repeated_names")

            self._click_start_upload()
            self.history_panel_wait_for_hid_ok(1)

        history_id = self.current_history_id()
        collection = self.dataset_populator.get_history_collection_details(history_id, hid=1)
        contents = self.dataset_populator.get_collection_element_contents(history_id, collection["id"])
        assert contents == {"quant.sf": "first\n", "treated.sf": "second\n", "quant_1.sf": "third\n"}

    @selenium_test
    def test_upload_activity_warns_about_pairs_that_do_not_match(self):
        """Files in the wrong order get a warning, sorting them fixes the pairs, and their names are kept."""
        doubtful_pairs = self.components.upload_activity.doubtful_pairs
        uploader = self.upload_context("local-file")
        with tempfile.TemporaryDirectory() as directory:
            for name in ["S1_R1.txt", "S2_R1.txt", "S1_R2.txt", "S2_R2.txt"]:
                path = Path(directory) / name
                path.write_text(f"{name}\n")
                uploader.stage_local_file(str(path))
            self._enable_collection_creation("Sorted Pairs", collection_type="list:paired")
            assert "2 of 2 may be wrong" in doubtful_pairs.wait_for_text()
            self.screenshot("upload_list_paired_doubtful")

            uploader.sort_by("name")
            doubtful_pairs.wait_for_absent_or_hidden()
            self.screenshot("upload_list_paired_sorted")

            self._click_start_upload()
            self.history_panel_wait_for_hid_ok(1)

        history_id = self.current_history_id()
        collection = self.dataset_populator.get_history_collection_details(history_id, hid=1)
        file_names = {}
        for pair in collection["elements"]:
            for element in pair["object"]["elements"]:
                dataset_id = element["object"]["id"]
                dataset = self.dataset_populator.get_history_dataset_details(history_id, dataset_id=dataset_id)
                file_name = dataset["created_from_basename"]
                # Each file contains its own name
                content = self.dataset_populator.get_history_dataset_content(history_id, dataset_id=dataset_id)
                assert content == f"{file_name}\n"
                file_names[pair["element_identifier"], element["element_identifier"]] = file_name
        assert file_names == {
            ("S1", "forward"): "S1_R1.txt",
            ("S1", "reverse"): "S1_R2.txt",
            ("S2", "forward"): "S2_R1.txt",
            ("S2", "reverse"): "S2_R2.txt",
        }
