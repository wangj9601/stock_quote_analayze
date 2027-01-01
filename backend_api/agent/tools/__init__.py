"""Agent 工具集统一注册入口。"""

from backend_api.agent.tools.action_tools import get_action_tools
from backend_api.agent.tools.board_tools import get_board_tools
from backend_api.agent.tools.checklist_tools import get_checklist_tools
from backend_api.agent.tools.doc_tools import get_doc_tools
from backend_api.agent.tools.portfolio_tools import get_portfolio_tools
from backend_api.agent.tools.registry import ToolRegistry
from backend_api.agent.tools.review_tools import get_review_tools
from backend_api.agent.tools.stock_tools import get_stock_tools
from backend_api.agent.tools.strategy_tools import get_strategy_tools


def build_default_registry() -> ToolRegistry:
    registry = ToolRegistry()
    for tool in (
        *get_stock_tools(),
        *get_strategy_tools(),
        *get_review_tools(),
        *get_board_tools(),
        *get_checklist_tools(),
        *get_portfolio_tools(),
        *get_doc_tools(),
        *get_action_tools(),
    ):
        registry.register(tool)
    return registry
