from typing import TYPE_CHECKING

from galaxy.structured_app import BasicSharedApp
from tool_shed.tools.data_tables import ToolShedToolDataTableManager

if TYPE_CHECKING:
    from tool_shed.managers.model_cache import ModelCache
    from tool_shed.repository_types.registry import Registry as RepositoryTypesRegistry
    from tool_shed.util.hgweb_config import HgWebConfigManager
    from tool_shed.webapp.model import mapping
    from tool_shed.webapp.security import CommunityRBACAgent


class ToolShedApp(BasicSharedApp):
    repository_types_registry: "RepositoryTypesRegistry"
    model: "mapping.ToolShedModelMapping"
    hgweb_config_manager: "HgWebConfigManager"
    security_agent: "CommunityRBACAgent"
    model_cache: "ModelCache"
    # Tool validation during metadata generation loads the same table types the Tool Shed does.
    validation_tool_data_table_manager_class = ToolShedToolDataTableManager
