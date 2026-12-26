"""同一 MCP 服务上的知识治理入口；管理员全局知识空间。"""
import inspect
from functools import wraps
from typing import Any

from memory_center.core.foundation.catalog import CatalogError
from memory_center.platform.assistant.tools import build_actions
from memory_center.platform.governance import ASSISTANT_TOOLS
from memory_center.service.personal_routes import KnowledgeInput, knowledge


def register_governance(mcp):
    if mcp.service_config.profile == 'personal':
        @mcp.tool(name='assistant_knowledge')
        def personal_knowledge(request: KnowledgeInput) -> dict[str, Any]:
            """知识库。create 起草，preview 预览，用户明确确认后用 confirmation_token 发布。read/list/search 查找，feedback 反馈。"""
            return knowledge(mcp.platform, mcp.actor(), request)
        return

    @mcp.tool()
    def assistant_knowledge(action: str = '', query: str = '', path: str = '', scope: str = '', limit: int = 10,
                            start_line: int = 1, max_chars: int = 12000, force: bool = False,
                            request: KnowledgeInput | None = None) -> dict[str, Any]:
        """知识库。用 request 执行 create、preview、确认后的 publish、read、list、search 和 feedback。
        旧 Wiki 接口仍用顶层 action 和 query/path 等参数，限管理员。两种格式不可混用。
        """
        actor = mcp.actor()
        if request is not None:
            if action or query or path or scope or force or (limit, start_line, max_chars) != (10, 1, 12000):
                raise CatalogError('PERSONAL_INVALID', '请勿混用个人知识和旧 Wiki 参数')
            return knowledge(mcp.platform, actor, request)
        return mcp.platform.governance.call('assistant_knowledge', dict(
            action=action, query=query, path=path, scope=scope, limit=limit, start_line=start_line,
            max_chars=max_chars, force=force), administrator=actor.id == 'admin')

    templates = build_actions(".", profile="full")

    def wrapper(tool, fn):
        @wraps(fn)
        def invoke(*args, **kwargs):
            manager = mcp.platform.governance
            bound = inspect.signature(fn).bind(*args, **kwargs)
            return manager.call(tool, dict(bound.arguments), administrator=mcp.actor().id == 'admin')
        return invoke

    for tool in sorted(ASSISTANT_TOOLS - {'assistant_knowledge'}):
        original = templates[tool]
        mcp.add_tool(wrapper(tool, original), name=tool)
