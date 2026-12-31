from uuid import uuid4

from galaxy.model import (
    InteractiveToolEntryPoint,
    Job,
)
from .framework import SeleniumIntegrationTestCase


class BaseInteractiveToolsSeleniumIntegration(SeleniumIntegrationTestCase):
    ensure_registered = True

    @classmethod
    def handle_galaxy_config_kwds(cls, config):
        super().handle_galaxy_config_kwds(config)
        config["interactivetools_enable"] = True

    def _create_it_job_with_entry_point(self, tool_port: int = 8888, name: str | None = None) -> tuple[int, int]:
        """Create a running job with one unconfigured entry point, owned by the browser's user."""
        # Use the browser's cookie-authenticated user, not the API interactor's
        # default: SSE connects under the Selenium-registered user, and the
        # dispatch's user_id must match or push_to_user finds no queues.
        user_info = self.api_get("users/current")
        user_id = self._decode_id(user_info["id"])
        sa_session = self._app.model.context
        job = Job()
        job.user_id = user_id
        job.tool_id = "interactivetool_simple"
        job.state = Job.states.RUNNING
        sa_session.add(job)
        sa_session.flush()
        ep = InteractiveToolEntryPoint(
            job=job,
            tool_port=tool_port,
            entry_url="/",
            name=name or f"selenium entry {uuid4()}",
            label="selenium",
            requires_domain=True,
            requires_path_in_url=False,
            requires_path_in_header_named=None,
        )
        sa_session.add(ep)
        sa_session.commit()
        return job.id, ep.id

    def _configure_entry_points(self, job_id: int) -> None:
        """Stub the runner's port-routing hook so the job's entry points become active."""
        job = self._app.model.context.get(Job, job_id)
        assert job is not None
        ports = {
            str(entry_point.tool_port): {"host": "host.invalid", "port": 12345, "protocol": "http"}
            for entry_point in job.interactivetool_entry_points
        }
        self._app.interactivetool_manager.configure_entry_points(job, ports)

    def _create_active_entry_point(self, name: str | None = None) -> tuple[int, int]:
        """Create a running job whose one entry point is already configured, so the client lists it as Running."""
        job_id, ep_id = self._create_it_job_with_entry_point(name=name)
        self._configure_entry_points(job_id)
        return job_id, ep_id

    def _mark_page(self) -> None:
        """Leave a mark on the page that a reload would wipe; see ``_assert_page_not_reloaded``."""
        self.execute_script("window.__interactive_tools_test_mark = true;")

    def _assert_page_not_reloaded(self) -> None:
        assert self.execute_script(
            "return window.__interactive_tools_test_mark === true;"
        ), "The page was reloaded since _mark_page()"

    def _running_entry_points(self) -> dict[str, dict]:
        """The browser user's entry points as the client's next refresh will see them, keyed by name."""
        return {entry_point["name"]: entry_point for entry_point in self.api_get("entry_points?running=true")}
