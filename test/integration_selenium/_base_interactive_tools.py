from dataclasses import dataclass
from uuid import uuid4

from galaxy.model import (
    InteractiveToolEntryPoint,
    Job,
)
from galaxy.security.idencoding import IdAsLowercaseAlphanumEncodingHelper
from .framework import SeleniumIntegrationTestCase


@dataclass(frozen=True)
class EntryPointHandle:
    """What a test needs to find an interactive tool entry point in the API, the pages and the database."""

    job_id: int
    id: str  # encoded the way the entry points API and a tool's address have it
    name: str


class BaseInteractiveToolsSeleniumIntegration(SeleniumIntegrationTestCase):
    ensure_registered = True

    @classmethod
    def handle_galaxy_config_kwds(cls, config):
        super().handle_galaxy_config_kwds(config)
        config["interactivetools_enable"] = True

    def _create_it_job_with_entry_point(self) -> EntryPointHandle:
        """Create a running job with one unconfigured entry point of a new name, owned by the browser's user."""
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
            tool_port=8888,
            entry_url="/",
            name=f"selenium entry {uuid4()}",
            label="selenium",
            requires_domain=True,
            requires_path_in_url=False,
            requires_path_in_header_named=None,
        )
        sa_session.add(ep)
        sa_session.commit()
        # Entry points have an encoding of their own, one that fits in a host name.
        encoded_id = IdAsLowercaseAlphanumEncodingHelper(self._app.security).encode_id(ep.id)
        assert ep.name is not None
        return EntryPointHandle(job_id=job.id, id=encoded_id, name=ep.name)

    def _configure_entry_points(self, entry_point: EntryPointHandle) -> None:
        """Stub the runner's port-routing hook so the entry point's job has its entry points active."""
        job = self._app.model.context.get(Job, entry_point.job_id)
        assert job is not None
        ports = {
            str(job_entry_point.tool_port): {"host": "host.invalid", "port": 12345, "protocol": "http"}
            for job_entry_point in job.interactivetool_entry_points
        }
        self._app.interactivetool_manager.configure_entry_points(job, ports)
