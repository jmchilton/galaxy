from types import SimpleNamespace

import pytest

from galaxy.exceptions import ConfigurationError
from tool_shed.webapp.app import require_tool_shed_url


def test_startup_fails_when_tool_shed_url_is_unset():
    with pytest.raises(ConfigurationError, match="tool_shed_url"):
        require_tool_shed_url(SimpleNamespace(tool_shed_url=None, config_hg_for_dev=None))


@pytest.mark.parametrize(
    "tool_shed_url,config_hg_for_dev",
    [("https://toolshed.example.org", None), (None, "True")],
)
def test_startup_allowed_when_url_is_set_or_in_dev_mode(tool_shed_url, config_hg_for_dev):
    require_tool_shed_url(SimpleNamespace(tool_shed_url=tool_shed_url, config_hg_for_dev=config_hg_for_dev))
