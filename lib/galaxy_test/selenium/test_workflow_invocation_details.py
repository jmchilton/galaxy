from galaxy_test.base.populators import RunJobsSummary
from galaxy_test.base.workflow_fixtures import (
    WORKFLOW_KEEP_SUCCESSFUL_DATASETS,
    WORKFLOW_KEEP_SUCCESSFUL_DATASETS_TEST_DATA,
    WORKFLOW_NESTED_WITH_FAILED_JOB,
    WORKFLOW_WITH_OUTPUT_COLLECTION,
    WORKFLOW_WITH_PAUSED_JOB,
    WORKFLOW_WITH_STEP_NEVER_STARTED,
)
from .framework import (
    managed_history,
    retry_assertion_during_transitions,
    selenium_test,
    SeleniumTestCase,
)


class TestWorkflowInvocationDetails(SeleniumTestCase):
    ensure_registered = True

    @selenium_test
    def test_job_details(self):
        gx_selenium_context = self
        history_id = gx_selenium_context.dataset_populator.new_history()
        gx_selenium_context.workflow_populator.run_workflow(
            WORKFLOW_WITH_OUTPUT_COLLECTION, history_id=history_id, assert_ok=True, wait=True
        )

        self.invocation_open_latest()

        invocations = self.components.invocations

        @retry_assertion_during_transitions
        def assert_progress_steps_note_contains(text):
            assert text in invocations.progress_steps_note.wait_for_visible().text

        assert_progress_steps_note_contains("3 of 3 steps successfully scheduled.")
        assert "2 of 2 jobs complete." in invocations.progress_jobs_note.wait_for_visible().text

        invocations.invocation_tab(label="Inputs").wait_for_and_click()
        invocations.input_details_title(label="text_input").wait_for_visible()
        assert "Test_Dataset" in invocations.input_details_name(label="text_input").wait_for_visible().text

        invocations.invocation_tab(label="Steps").wait_for_and_click()
        assert "Step 1: text_input" in invocations.step_title(order_index="0").wait_for_visible().text
        assert "Step 2: split_up" in invocations.step_title(order_index="1").wait_for_visible().text
        assert "Step 3: paired" in invocations.step_title(order_index="2").wait_for_visible().text

        invocations.step_details(order_index="1").wait_for_and_click()
        invocations.step_job_details(order_index="1").wait_for_visible()

        self.sleep_for(self.wait_types.UX_RENDER)
        self.screenshot("invocation_step_jobs")

        invocations.step_job_information(order_index="1").wait_for_visible()
        assert (
            "collection_creates_pair"
            in invocations.step_job_information_tool_id(order_index="1").wait_for_visible().text
        )

        # switch to outputs tab
        invocations.step_outputs_tab_link.wait_for_and_click()

        invocations.step_output_collection(order_index="1").wait_for_visible()
        invocations.step_output_collection_toggle(order_index="1").wait_for_and_click()
        invocations.step_output_collection_element_identifier(element_identifier="forward").wait_for_and_click()
        datatype = invocations.step_output_collection_element_datatype(order_index="1").wait_for_text()
        assert datatype == "txt"

    @selenium_test
    @managed_history
    def test_debug_tab_lists_subworkflow_with_failed_job(self):
        self.open_debug_tab_of_failed_run(WORKFLOW_NESTED_WITH_FAILED_JOB, "1 failed, 2 of 2 jobs finished.")

        invocations = self.components.invocations
        assert "failing_subworkflow" in invocations.step_title(order_index=2).wait_for_visible().text
        assert "failed" in invocations.step_details(order_index=2).wait_for_visible().text
        invocations.step_title(order_index=1).assert_absent()
        self.screenshot("invocation_debug_failed_subworkflow")

    @selenium_test
    @managed_history
    def test_debug_tab_lists_failed_steps_after_step_never_started(self):
        self.open_debug_tab_of_failed_run(WORKFLOW_WITH_STEP_NEVER_STARTED, "2 failed, 3 of 3 jobs finished.")

        invocations = self.components.invocations
        assert "first_failure" in invocations.step_title(order_index=1).wait_for_visible().text
        assert "second_failure" in invocations.step_title(order_index=4).wait_for_visible().text
        assert "failed" in invocations.step_details(order_index=4).wait_for_visible().text
        invocations.step_title(order_index=3).assert_absent()
        self.screenshot("invocation_debug_step_never_started")

        # Opening the step shows its job, not that it hasn't been scheduled
        invocations.step_details(order_index=4).wait_for_and_click()
        assert "exit_code_from_file" in invocations.step_job_information_tool_id(order_index=4).wait_for_text()

    @selenium_test
    @managed_history
    def test_failed_run_with_paused_job(self):
        self.open_debug_tab_of_failed_run(WORKFLOW_WITH_PAUSED_JOB, "1 failed, 1 paused, 1 of 2 jobs finished.")

        invocations = self.components.invocations
        assert "fails" in invocations.step_title(order_index=1).wait_for_visible().text
        invocations.step_title(order_index=2).assert_absent()
        invocations.invocation_tab_enabled(label="Report").wait_for_visible()
        invocations.invocation_tab_enabled(label="Export").wait_for_visible()
        self.screenshot("invocation_debug_paused_job")

        # The run can still be cancelled, which deletes the paused job. The open tab follows.
        invocations.invocation_tab(label="Steps").wait_for_and_click()
        invocations.step_in_state(order_index=2, state="paused").wait_for_visible()
        invocations.cancel_button.wait_for_and_click()
        invocations.cancel_button.wait_for_absent(wait_type=self.wait_types.JOB_COMPLETION)
        self.assert_progress_jobs_note_is("1 failed, 1 deleted, 2 of 2 jobs finished.")
        invocations.step_in_state(order_index=2, state="deleted").wait_for_visible()
        invocations.invocation_tab(label="Debug").wait_for_and_click()
        assert "waits" in invocations.step_title(order_index=2).wait_for_visible().text
        self.screenshot("invocation_debug_cancelled_paused_job")

    @selenium_test
    @managed_history
    def test_resumed_paused_job(self):
        run = self.open_debug_tab_of_failed_run(WORKFLOW_WITH_PAUSED_JOB, "1 failed, 1 paused, 1 of 2 jobs finished.")
        invocations = self.components.invocations
        invocations.invocation_tab(label="Steps").wait_for_and_click()
        invocations.step_in_state(order_index=2, state="paused").wait_for_visible()

        # Running the failed job again with an input that lets it succeed resumes the paused one. The open tab follows.
        history_id = self.current_history_id()
        succeeds = self.dataset_populator.new_dataset(history_id, content="0")
        [failed_job] = run.jobs_for_tool("exit_code_from_file")
        [paused_job] = run.jobs_for_tool("cat")
        rerun = self.dataset_populator.run_tool(
            "exit_code_from_file",
            {"input": {"src": "hda", "id": succeeds["id"]}, "rerun_remap_job_id": failed_job["id"]},
            history_id,
        )
        self.dataset_populator.wait_for_job(rerun["jobs"][0]["id"], assert_ok=True)
        self.dataset_populator.wait_for_job(paused_job["id"], assert_ok=True)
        # The run can be cancelled until the page knows that all its jobs are done
        invocations.cancel_button.wait_for_absent(wait_type=self.wait_types.JOB_COMPLETION)
        invocations.step_in_state(order_index=2, state="ok").wait_for_visible()
        invocations.invocation_tab_enabled(label="Report").wait_for_visible()
        self.history_panel_wait_for_hid_ok(3)
        self.screenshot("invocation_steps_resumed_job")

    def open_debug_tab_of_failed_run(self, workflow: str, jobs_note: str) -> RunJobsSummary:
        """Run a workflow whose ``exit_code`` input makes jobs fail, and open its invocation's Debug tab."""
        run = self.workflow_populator.run_workflow(
            workflow,
            test_data={"exit_code": "1"},
            history_id=self.current_history_id(),
            assert_ok=False,
        )
        self.invocation_open_latest()
        self.assert_progress_jobs_note_is(jobs_note)
        self.components.invocations.invocation_tab(label="Debug").wait_for_and_click()
        return run

    @retry_assertion_during_transitions
    def assert_progress_jobs_note_is(self, text: str):
        assert self.components.invocations.progress_jobs_note.wait_for_visible().text == text

    @selenium_test
    @managed_history  # failed job messes with some history wait code we probably shouldn't be using
    def test_invocation_step_jobs_with_failed_jobs(self):
        """Test invocation step jobs view with mixed successful and failed jobs.

        This test verifies:
        - The jobs progress bar says how many jobs failed
        - Job state counters (ok and error) display correctly for steps with mixed job states
        - Filtering by failed jobs works correctly
        - Debug tab shows only failed steps
        - Failed steps can be expanded in debug view
        """
        history_id = self.current_history_id()
        self.workflow_populator.run_workflow(
            WORKFLOW_KEEP_SUCCESSFUL_DATASETS,
            test_data=WORKFLOW_KEEP_SUCCESSFUL_DATASETS_TEST_DATA,
            history_id=history_id,
            assert_ok=False,
        )

        # Open the first invocation
        self.invocation_open_latest()

        invocations = self.components.invocations
        self.assert_progress_jobs_note_is("1 failed, 4 of 4 jobs finished.")
        invocations.graph.wait_for_visible()
        self.screenshot("invocation_progress_with_failed_jobs")

        # Navigate to Steps tab
        invocations.invocation_tab(label="Steps").wait_for_and_click()

        # Click on a step with multiple mixed failed and successful jobs
        invocations.step_details(order_index="1").wait_for_and_click()
        invocations.step_job_details(order_index="1").wait_for_visible()

        # Verify job state counters
        okay_counter = invocations.step_job_details_state_counter(state="ok").wait_for_visible()
        failed_counter = invocations.step_job_details_state_counter(state="error").wait_for_visible()
        assert okay_counter.get_attribute("data-count") == "1"
        assert failed_counter.get_attribute("data-count") == "1"
        self.screenshot("invocation_steps_view_with_failed_jobs")

        # Filter by failed jobs
        invocations.step_job_details_state_counter(state="error").wait_for_and_click()
        self.screenshot("invocation_steps_view_with_failed_jobs_failed_jobs_list")

        # Navigate to Debug tab
        invocations.invocation_tab(label="Debug").wait_for_and_click()

        # Verify the failed step appears here and the successful step doesn't
        self.screenshot("invocation_steps_view_with_failed_jobs_debug_landing")
        invocations.step_title(order_index=1).wait_for_and_click()
        invocations.step_title(order_index=2).assert_absent()
        self.screenshot("invocation_steps_view_with_failed_jobs_debug_job_expanded")

    def invocation_open_latest(self):
        # TODO: migrate retry_assertion_during_transitions to navigates_galaxy.py so this
        # can be moved there.

        # open invocations panel
        self.home()
        self.components.invocations.activity.wait_for_and_click()

        invocations = self.components.invocations
        invocations.invocations_panel_list.wait_for_visible()

        @retry_assertion_during_transitions
        def assert_has_row():
            invocations.invocations_panel_list_items.wait_for_visible()
            invocation_rows = invocations.invocations_panel_list_items.all()
            assert len(invocation_rows) > 0
            return invocation_rows[0]

        assert_has_row()

        invocations.state_details.assert_absent()
        details = invocations.invocations_panel_list_items.all()[0]
        details.click()
        invocations.state_details.wait_for_visible()

        # close invocations panel
        self.components.invocations.activity.wait_for_and_click()
