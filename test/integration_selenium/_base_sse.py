"""Shared setup for integration Selenium tests of updates pushed by server-sent events (SSE)."""

from galaxy.util.wait import wait_on
from .framework import SeleniumIntegrationTestCase

SSE_EVENT_TIMEOUT_SECONDS = 15


class BaseSSESeleniumIntegration(SeleniumIntegrationTestCase):
    """Base for tests of a Galaxy that serves updates by SSE.

    With ``enable_sse_updates`` the client listens for pushed events in place of polling.
    """

    ensure_registered = True
    sse_connect_timeout_seconds = 15

    @classmethod
    def handle_galaxy_config_kwds(cls, config):
        super().handle_galaxy_config_kwds(config)
        config["enable_sse_updates"] = True
        # Without Celery, events are dispatched synchronously, on the path these tests assert on.
        config["enable_celery_tasks"] = False

    def _wait_for_sse_connected(self) -> None:
        """Block until the frontend confirms the SSE pipeline is live.

        Without this gate, a polling fallback can silently mask a broken SSE
        pipeline: the UI would still update, and the test would falsely pass.
        """
        wait_on(
            lambda: True if self.execute_script("return window.__galaxy_sse_connected === true") else None,
            "window.__galaxy_sse_connected === true",
            timeout=self.sse_connect_timeout_seconds,
        )

    def _last_sse_event_ts(self) -> int:
        """Return the last SSE event timestamp recorded by the composable, or 0."""
        return self.execute_script("return window.__galaxy_sse_last_event_ts || 0") or 0

    def _wait_for_sse_event_after(self, baseline_ts: int) -> None:
        """Block until an SSE event arrives after ``baseline_ts``.

        Guards against an update that comes from polling rather than a push:
        ``__galaxy_sse_last_event_ts`` only advances when the composable's event listener fires.
        """
        wait_on(
            lambda: True if self._last_sse_event_ts() > baseline_ts else None,
            "window.__galaxy_sse_last_event_ts advanced past baseline",
            timeout=SSE_EVENT_TIMEOUT_SECONDS,
        )
