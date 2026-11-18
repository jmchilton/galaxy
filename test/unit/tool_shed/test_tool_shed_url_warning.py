import logging
from types import SimpleNamespace

import pytest

from tool_shed.webapp.app import warn_if_tool_shed_url_unset


def _warnings(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


def test_startup_warns_when_tool_shed_url_is_unset(caplog):
    with caplog.at_level(logging.WARNING, logger="tool_shed.webapp.app"):
        warn_if_tool_shed_url_unset(SimpleNamespace(tool_shed_url=None, config_hg_for_dev=None))
    (message,) = _warnings(caplog)
    assert "Host header" in message
    assert "tool_shed_url" in message


@pytest.mark.parametrize(
    "tool_shed_url,config_hg_for_dev",
    [("https://toolshed.example.org", None), (None, "True")],
)
def test_startup_does_not_warn_when_url_is_set_or_in_dev_mode(caplog, tool_shed_url, config_hg_for_dev):
    with caplog.at_level(logging.WARNING, logger="tool_shed.webapp.app"):
        warn_if_tool_shed_url_unset(SimpleNamespace(tool_shed_url=tool_shed_url, config_hg_for_dev=config_hg_for_dev))
    assert _warnings(caplog) == []
