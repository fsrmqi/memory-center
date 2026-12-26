"""个人空间的 MCP 和管理 API 共用动作合同。"""
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from memory_center.core.foundation.catalog import CatalogError
from memory_center.platform.personal import calendar_period, require_personal
from memory_center.platform.personal_evidence import feedback
from memory_center.service.admin import require_admin

RecordAction = Literal['capture', 'search', 'read', 'update', 'archive', 'restore', 'link', 'unlink']
ReviewAction = Literal['collect', 'save', 'read', 'list']
CandidateAction = Literal['create', 'list', 'read', 'reject', 'preview', 'publish',
                          'feedback', 'withdraw', 'supersede', 'reaffirm']


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class RecordInput(Input):
    action: RecordAction
    record_id: str = ''
    revision: int = 0
    content: str | None = None
    tags: list[str] | None = None
    source: str | None = None
    event_source: str = Field(default='', max_length=160)
    event_id: str = Field(default='', max_length=200)
    occurred_at: str = ''
    idempotency_key: str = ''
    start: str = ''
    end: str = ''
    query: str = ''
    tag: str = ''
    cursor: str = ''
    limit: int = Field(default=20, ge=1, le=100)
    state: Literal['active', 'archived'] = 'active'
    workspace_id: str = ''
    evidence_ref: str = Field(default='', max_length=100)


class RecordPageInput(Input):
    page: int = Field(default=1, ge=1)
    page_size: Literal[10, 20, 50] = 10
    query: str = Field(default='', max_length=200)
    state: Literal['active', 'archived'] = 'active'


class ReviewSource(Input):
    id: str
    revision: int = Field(ge=1)


class TodoInput(Input):
    action: Literal['create', 'list', 'complete', 'reopen', 'reschedule']
    todo_id: str = Field(default='', max_length=100)
    revision: int = Field(default=0, ge=0)
    title: str = Field(default='', max_length=160)
    due_at: str = Field(default='', max_length=64)
    source: ReviewSource | None = None
    record_content: str | None = Field(default=None, max_length=10000)
    include_source: bool = False
    idempotency_key: str = Field(default='', max_length=200)
    state: Literal['open', 'done'] = 'open'
    cursor: str = Field(default='', max_length=100)
    limit: int = Field(default=20, ge=1, le=100)


class ReviewMaterial(ReviewSource):
    kind: Literal['record', 'project_task'] = 'record'


class CandidateMaterial(ReviewSource):
    kind: Literal['record', 'review', 'project_task'] = 'record'


class ReviewInput(Input):
    action: ReviewAction
    review_id: str = ''
    start: str = ''
    end: str = ''
    timezone: str = 'UTC'
    preset: Literal['', 'day', 'week'] = ''
    cursor: str = ''
    limit: int = Field(default=20, ge=1, le=100)
    summary: str = ''
    sources: list[ReviewMaterial] = Field(default_factory=list, max_length=100)
    project_task_ids: list[str] = Field(default_factory=list, max_length=20)
    include_follow_ups: bool = False


class CandidateInput(Input):
    action: CandidateAction
    candidate_id: str = ''
    query: str = Field(default='', max_length=200)
    reusable_only: bool = False
    outcome: Literal['', 'success', 'failure', 'counterexample', 'not_applicable', 'unverified'] = ''
    note: str = Field(default='', max_length=2000)
    replacement_id: str = Field(default='', max_length=100)
    revision: int = 0
    title: str = ''
    content: str = ''
    applicability: str = ''
    sources: list[CandidateMaterial] = Field(default_factory=list, max_length=20)
    confirmation_token: str = Field(default='', max_length=200)
    cursor: str = ''
    limit: int = Field(default=20, ge=1, le=100)


def records(platform, actor, value):
    service = platform.personal
    match value.action:
        case 'capture':
            return service.capture(actor, value.content or '', value.tags or [], value.source or '',
                                   value.occurred_at, value.idempotency_key, value.event_source, value.event_id)
        case 'read':
            return service.read(actor, value.record_id)
        case 'search':
            return service.search(actor, value.start, value.end, value.query, value.cursor, value.limit,
                                  value.state, value.workspace_id, value.tag)
        case _:
            if value.action == 'link' and value.evidence_ref:
                require_personal(actor, write=True)
                platform.validate_wiki_refs(actor, value.workspace_id, [value.evidence_ref])
            return service.mutate(actor, value.action, value.record_id, value.revision, value.content, value.tags,
                                  value.source, value.occurred_at, value.workspace_id, value.evidence_ref)


def reviews(service, actor, value):
    start, end = value.start, value.end
    if value.preset:
        if value.action != 'collect' or start or end:
            raise CatalogError('PERSONAL_INVALID', '预设时段仅能用于收集，请勿同时传入日期范围')
        start, end = calendar_period(value.preset, value.timezone)
    match value.action:
        case 'collect':
            result = service.collect(actor, start, end, value.timezone, value.cursor, value.limit, value.project_task_ids)
            if value.include_follow_ups:
                result['follow_ups'] = service.review_todos(actor, start, end, value.timezone, value.limit)
            return result
        case 'save':
            return service.save_review(actor, value.start, value.end, value.timezone, value.summary,
                                       [item.model_dump() for item in value.sources])
        case 'list':
            return service.list_reviews(actor, value.cursor, value.limit)
        case _:
            return service.read_review(actor, value.review_id)


def candidates(service, actor, value):
    match value.action:
        case 'create':
            return service.create(actor, value.title, value.content, value.applicability,
                                  [item.model_dump() for item in value.sources])
        case 'read':
            return service.read(actor, value.candidate_id)
        case 'list':
            return service.list(actor, value.cursor, value.limit, query=value.query,
                                reusable_only=value.reusable_only, applicability=value.applicability)
        case 'feedback' | 'withdraw' | 'supersede' | 'reaffirm':
            return feedback(service, actor, value)
        case _:
            return service.decide(actor, value.action, value.candidate_id, value.revision, value.confirmation_token)


def todos(service, actor, value):
    match value.action:
        case 'create':
            return service.create_todo(actor, value.title, value.due_at,
                                       value.source.model_dump() if value.source else None, value.idempotency_key,
                                       value.record_content)
        case 'list':
            return service.list_todos(actor, value.state, value.cursor, value.limit, value.include_source)
        case _:
            return service.change_todo(actor, value.action, value.todo_id, value.revision, value.due_at)


def register_personal(mcp):
    @mcp.tool()
    def assistant_record(request: RecordInput) -> dict[str, Any]:
        """保存、查询或修订个人记录，无需登记项目。"""
        return records(mcp.platform, mcp.actor(), request)

    @mcp.tool()
    def assistant_review(request: ReviewInput) -> dict[str, Any]:
        """按时间收集个人记录，保存或读取带来源修订的回顾。"""
        return reviews(mcp.platform.personal, mcp.actor(), request)

    @mcp.tool()
    def assistant_candidate(request: CandidateInput) -> dict[str, Any]:
        """从个人记录提炼知识。预览后由管理员确认发布。list 可按 query、applicability、reusable_only 查找，复用前 read 核对状态与适用范围，feedback 记录结果。"""
        return candidates(mcp.platform.personal_candidates, mcp.actor(), request)

    @mcp.tool()
    def assistant_todo(request: TodoInput) -> dict[str, Any]:
        """管理个人待办。创建时可用 record_content 同时保存用户原话，或用 source 引用已有记录及修订。截止时间须带时区偏移。"""
        return todos(mcp.platform.personal, mcp.actor(), request)


def personal_router():
    router = APIRouter(prefix='/api/v1/personal', tags=['personal'], dependencies=[Depends(require_admin)])

    @router.post('/records')
    def record(request: Request, body: RecordInput):
        platform = request.app.state.platform
        return records(platform, platform.administrator(), body)

    @router.post('/records/page')
    def record_page(request: Request, body: RecordPageInput):
        platform = request.app.state.platform
        return platform.personal.search(platform.administrator(), query=body.query,
                                        state=body.state, limit=body.page_size, page=body.page)

    @router.post('/reviews')
    def review(request: Request, body: ReviewInput):
        platform = request.app.state.platform
        return reviews(platform.personal, platform.administrator(), body)

    @router.post('/candidates')
    def candidate(request: Request, body: CandidateInput):
        platform = request.app.state.platform
        return candidates(platform.personal_candidates, platform.administrator(), body)

    @router.post('/todos')
    def todo(request: Request, body: TodoInput):
        platform = request.app.state.platform
        return todos(platform.personal, platform.administrator(), body)

    @router.get('/export')
    def export(request: Request, response: Response):
        platform = request.app.state.platform
        response.headers['Cache-Control'] = 'no-store'
        return platform.personal.export(platform.administrator())

    return router
