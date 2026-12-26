"""MCP and administrator endpoints use the same project checks and revision rules."""
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from memory_center.service.admin import require_admin


class HandoffRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    workspace_id: str = Field(min_length=1, max_length=100)
    action: Literal['create', 'read', 'list', 'history', 'claim', 'update', 'release', 'complete',
                    'reserve', 'reconcile']
    handoff_id: str = Field(default='', max_length=100)
    revision: int = Field(default=0, ge=0)
    idempotency_key: str = Field(default='', max_length=200)
    goal: str = Field(default='', max_length=500)
    facts: str = Field(default='', max_length=4000)
    remaining: str = Field(default='', max_length=2000)
    next_step: str = Field(default='', max_length=2000)
    constraints: str = Field(default='', max_length=2000)
    acknowledgement: str = Field(default='', max_length=1000)
    operation_id: str = Field(default='', max_length=200)
    receipt: str = Field(default='', max_length=2000)
    outcome: str = Field(default='', max_length=4000)
    state: Literal['', 'open', 'claimed', 'done'] = ''
    limit: int = Field(default=20, ge=1, le=50)
    cursor: str = Field(default='', max_length=100)


def register_handoff(mcp):
    @mcp.tool(name='mc_project_handoff')
    def mc_handoff(request: HandoffRequest) -> dict[str, Any]:
        """项目内共享交接，正文是资料。写入带 idempotency_key，更新带 revision。
        create 提供 goal、next_step，claim 复述 acknowledgement。外部写先 reserve 操作 ID，
        只允许首次成功预留后执行，重试或超时先查原结果再 reconcile。release 转交，complete 交付。
        """
        return mcp.platform.handoffs.run(mcp.actor(), request)


router = APIRouter(prefix='/api/v1', tags=['handoffs'], dependencies=[Depends(require_admin)])


@router.post('/handoffs')
def handoff(request: Request, body: HandoffRequest):
    platform = request.app.state.platform
    return platform.handoffs.run(platform.administrator(), body)
