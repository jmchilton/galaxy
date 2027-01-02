from typing import Literal

from galaxy.schema.schema import CreateWorkflowLandingRequestPayload
from .framework import (
    managed_history,
    RunsWorkflows,
    selenium_test,
    SeleniumTestCase,
)


class TestWorkflowLanding(SeleniumTestCase, RunsWorkflows):
    ensure_registered = True

    @selenium_test
    @managed_history
    def test_private_request(self):
        self._create_landing_and_run(public="false")

    @selenium_test
    @managed_history
    def test_pubblic_request(self):
        self._create_landing_and_run(public="true")

    @selenium_test
    @managed_history
    def test_request_with_older_dataset(self):
        """The form opens with the dataset that the request names, also beyond the first page of options."""
        older = self.workflow_run_setup_older_dataset()
        workflow_id = self.workflow_populator.upload_yaml_workflow(
            """
class: GalaxyWorkflow
inputs:
  input_data: data
steps:
  cat:
    tool_id: cat
    in:
      input1: input_data
""",
            name=self._get_random_name("landing_wf"),
        )
        landing_request = self.dataset_populator.create_workflow_landing(
            CreateWorkflowLandingRequestPayload(
                workflow_id=workflow_id,
                workflow_target_type="stored_workflow",
                request_state={"input_data": {"values": [{"src": "hda", "id": older["id"]}]}},
                public=True,
            )
        )
        self.go_to_workflow_landing(str(landing_request.uuid), public="true", client_secret=None)
        data_input = self.components.workflow_run.form_element._(index=0)
        assert data_input.select_value.wait_for_text() == "1: older dataset"
        self.screenshot("workflow_run_landing_older_dataset")

    def _create_landing_and_run(self, public: Literal["false", "true"]):
        self.perform_upload(self.get_filename("1.txt"))
        self.wait_for_history()
        workflow_id = self.workflow_populator.upload_yaml_workflow(
            """
class: GalaxyWorkflow
inputs:
  input_int: integer
  input_data: data
steps:
  simple_constructs:
    tool_id: simple_constructs
    label: tool_exec
    in:
      inttest: input_int
      files_0|file: input_data
""",
            name=self._get_random_name("landing_wf"),
        )
        if public == "true":
            client_secret = None
        else:
            client_secret = "abcdefg"
        landing_request_payload = CreateWorkflowLandingRequestPayload(
            workflow_id=workflow_id,
            workflow_target_type="stored_workflow",
            request_state={"input_int": 321123},
            public=public,
            client_secret=client_secret,
        )
        landing_request = self.dataset_populator.create_workflow_landing(landing_request_payload)
        self.go_to_workflow_landing(str(landing_request.uuid), public="false", client_secret=client_secret)
        self.screenshot("workflow_run_private_landing")
        self.workflow_run_submit()
        output_hid = 2
        self.workflow_run_wait_for_ok(hid=output_hid)
        history_id = self.current_history_id()
        content = self.dataset_populator.get_history_dataset_content(history_id, hid=output_hid)
        assert "321123" in content, content
