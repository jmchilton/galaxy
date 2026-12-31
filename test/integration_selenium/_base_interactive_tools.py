from dataclasses import dataclass
from uuid import uuid4

from galaxy.model import (
    HistoryDatasetAssociation,
    InteractiveToolEntryPoint,
    Job,
)
from galaxy.security.idencoding import IdAsLowercaseAlphanumEncodingHelper
from .framework import SeleniumIntegrationTestCase


@dataclass(frozen=True)
class StubbedEntryPoint:
    """An interactive tool entry point written straight to the database, and the job it belongs to."""

    job_id: int
    id: str  # encoded the way the entry points API and a tool's address have it
    name: str


class BaseInteractiveToolsSeleniumIntegration(SeleniumIntegrationTestCase):
    ensure_registered = True

    @classmethod
    def handle_galaxy_config_kwds(cls, config):
        super().handle_galaxy_config_kwds(config)
        config["interactivetools_enable"] = True

    def _create_it_job_with_entry_point(self, output_hda_id: str | None = None) -> StubbedEntryPoint:
        """Create a running job with one unconfigured entry point of a new name, owned by the browser's user.

        ``output_hda_id`` (encoded) makes that dataset an output of the job, which is how
        the history panel ties a dataset to its running tool.
        """
        # Use the browser's cookie-authenticated user, not the API interactor's
        # default: SSE connects under the Selenium-registered user, and the
        # dispatch's user_id must match or push_to_user finds no queues.
        user_info = self.api_get("users/current")
        user_id = self._decode_id(user_info["id"])
        name = f"selenium entry {uuid4()}"
        sa_session = self._app.model.context
        job = Job()
        job.user_id = user_id
        job.tool_id = "interactivetool_simple"
        job.state = Job.states.RUNNING
        if output_hda_id is not None:
            hda = sa_session.get(HistoryDatasetAssociation, self._decode_id(output_hda_id))
            assert hda is not None
            job.add_output_dataset("output", hda)
        sa_session.add(job)
        sa_session.flush()
        ep = InteractiveToolEntryPoint(
            job=job,
            tool_port=8888,
            entry_url="/",
            name=name,
            label="selenium",
            requires_domain=True,
            requires_path_in_url=False,
            requires_path_in_header_named=None,
        )
        sa_session.add(ep)
        sa_session.commit()
        # Entry points have an encoding of their own, one that fits in a host name.
        encoded_id = IdAsLowercaseAlphanumEncodingHelper(self._app.security).encode_id(ep.id)
        return StubbedEntryPoint(job_id=job.id, id=encoded_id, name=name)

    def _configure_entry_points(self, entry_point: StubbedEntryPoint) -> None:
        """Stub the runner's port-routing hook so the entry point's job has its entry points active."""
        job = self._app.model.context.get(Job, entry_point.job_id)
        assert job is not None
        ports = {
            str(job_entry_point.tool_port): {"host": "host.invalid", "port": 12345, "protocol": "http"}
            for job_entry_point in job.interactivetool_entry_points
        }
        self._app.interactivetool_manager.configure_entry_points(job, ports)

    def _create_active_entry_point(self, output_hda_id: str | None = None) -> StubbedEntryPoint:
        """Create a running job whose one entry point is already configured, so the client lists it as Running."""
        entry_point = self._create_it_job_with_entry_point(output_hda_id=output_hda_id)
        self._configure_entry_points(entry_point)
        return entry_point

    def _assert_stopped(self, entry_point: StubbedEntryPoint) -> None:
        """Assert the server no longer lists ``entry_point``, so the client's next refresh won't bring it back."""
        running_ids = [running["id"] for running in self.api_get("entry_points?running=true")]
        assert entry_point.id not in running_ids

    def _stop_entry_point(self, entry_point: StubbedEntryPoint) -> None:
        """Stop ``entry_point`` through the API, as another tab or a script would."""
        self.api_delete(f"entry_points/{entry_point.id}", raw=True).raise_for_status()

    def _assert_entry_point_address(self, address: str, entry_point: StubbedEntryPoint) -> None:
        """Assert ``address`` goes to ``entry_point`` itself, whose host starts with its id."""
        assert f"//{entry_point.id}-" in address, address

    def _record_window_open(self) -> None:
        """Replace ``window.open`` on the current page with a recorder; see ``_wait_for_window_open``.

        A stubbed tool has no server behind its address, so a tab opened on it has nothing to load.
        """
        self.execute_script(
            "window.__opened = []; window.open = (url, target) => { window.__opened.push([url, target]); return null; };"
        )

    def _wait_for_window_open(self) -> tuple[str, str]:
        """The address and target of the first window the page asked for since ``_record_window_open``."""
        url, target = self._wait_on(
            lambda: self.execute_script("return window.__opened[0] || null;"),
            "the page to open a window",
            wait_type=self.wait_types.UX_TRANSITION,
        )
        return url, target
