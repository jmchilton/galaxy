"""Tool data tables as the Tool Shed loads them.

Every table definition the Tool Shed sees comes from a repository's
tool_data_table_conf.xml.sample, so only plain tabular tables backed by files
shipped in the repository are supported.
"""

from copy import deepcopy

from galaxy.tool_util.data import (
    TabularToolDataTable,
    ToolDataTableManager,
)
from galaxy.util import Element
from galaxy.util.path import StrPath


class ToolShedTabularToolDataTable(TabularToolDataTable):
    def configure_and_load(
        self,
        config_element: Element,
        tool_data_path: StrPath | None,
        from_shed_config: bool = False,
        url_timeout: float = 10,
    ) -> None:
        # Tables are only needed to validate tools, so remote sources are skipped
        # rather than fetched by the Tool Shed.
        config_element = deepcopy(config_element)
        for file_element in config_element.findall("file"):
            if file_element.get("path") is None and file_element.get("url") is not None:
                config_element.remove(file_element)
        super().configure_and_load(
            config_element, tool_data_path, from_shed_config=from_shed_config, url_timeout=url_timeout
        )


class ToolShedToolDataTableManager(ToolDataTableManager):
    # Validating tools only needs a table's columns and values, which the
    # tabular type provides; other types such as refgenie also need their own
    # configuration processed.
    tool_data_table_types = {ToolShedTabularToolDataTable.type_key: ToolShedTabularToolDataTable}
