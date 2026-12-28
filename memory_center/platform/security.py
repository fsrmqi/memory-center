"""凭据授权、主体与空间上下文；哈希凭据，不接受 cwd 作为授权。"""
import hashlib
import hmac
import secrets
from dataclasses import dataclass

from memory_center.core.foundation.catalog import CatalogError
from memory_center.platform.personal import PERSONAL_TOOLS, SEARCH_SOURCES
from memory_center.platform.store import identity, now

READ_TOOLS = {'mc_service_status', 'mc_workspaces', 'mc_lookup', 'mc_analyze', 'mc_ref', 'mc_resume', 'mc_job_status'}
WRITE_TOOLS = READ_TOOLS | {'mc_start', 'mc_close', 'mc_memory_write', 'mc_wiki_write', 'mc_index', 'mc_job_cancel'}


@dataclass(frozen=True)
class Principal:
    id: str
    workspaces: tuple[str, ...]
    tools: frozenset[str]
    writable: bool = False
    personal: str = ''
    search_sources: tuple[str, ...] = SEARCH_SOURCES


ANONYMOUS = Principal('anonymous', (), frozenset({'mc_service_status'}))


class Access:
    personal_only = False

    def __init__(self, store, catalog):
        self.store, self.catalog = store, catalog

    def issue(self, name, workspace_ids, writable=False, tools=None, rate=60, personal='', search_sources=None):
        if personal not in {'', 'read', 'write'}:
            raise CatalogError('POLICY_INVALID', '个人权限无效')
        if (not workspace_ids and not personal) or len(workspace_ids) > 100:
            raise CatalogError('SCOPE_INVALID', '请选择 1–100 个项目')
        for workspace_id in workspace_ids:
            self.catalog.get(workspace_id)
        allowed = (WRITE_TOOLS if writable else READ_TOOLS) if workspace_ids else {'mc_service_status'}
        if personal:
            allowed = allowed | (PERSONAL_TOOLS if tools is not None else PERSONAL_TOOLS - {'assistant_search'})
        if personal and tools is not None:
            allowed = allowed | {'assistant_knowledge'}
        if self.personal_only:
            allowed = {'mc_service_status'}
            if personal:
                allowed |= {'assistant_search', 'assistant_record', 'assistant_todo', 'assistant_review', 'assistant_knowledge'}
        selected = set(tools) if tools is not None else allowed
        if not selected <= allowed or not 1 <= rate <= 600:
            raise CatalogError('POLICY_INVALID', '工具或速率超出权限范围')
        if search_sources is not None and ('assistant_search' not in selected or not search_sources
                                           or not set(search_sources) <= set(SEARCH_SOURCES)):
            raise CatalogError('POLICY_INVALID', '请检查统一检索授权范围')
        token = secrets.token_urlsafe(32)
        item = self.store.create('credential', {'name': name, 'workspace_ids': sorted(set(workspace_ids)),
                                                'tools': sorted(selected), 'writable': writable,
                                                'rate': rate, 'revoked': False,
                                                **({'personal': personal} if personal else {}),
                                                **({'search_sources': sorted(set(search_sources))} if search_sources else {}),
                                                'digest': hashlib.sha256(token.encode()).hexdigest()})
        self.store.audit('admin', 'credential.issue', record_id=item['id'])
        return dict(self.public(item), token=token)

    def public(self, item):
        result = {key: value for key, value in item.items() if key != 'digest'}
        result['tools'] = [tool for tool in item['tools'] if tool in WRITE_TOOLS or tool in PERSONAL_TOOLS or tool == 'assistant_knowledge']
        return result

    def authenticate(self, token):
        if not token:
            return ANONYMOUS
        digest = hashlib.sha256(token.encode()).hexdigest()
        for item in self.store.list('credential', limit=1000):
            if not item['revoked'] and hmac.compare_digest(digest, item['digest']):
                return Principal(item['id'], tuple(item['workspace_ids']), frozenset(self.public(item)['tools']),
                                 item['writable'], item.get('personal', ''),
                                 tuple(item.get('search_sources', SEARCH_SOURCES)))
        raise CatalogError('UNAUTHORIZED', '凭据无效或已撤销')

    def scope(self, actor, workspace_id, write=False):
        if workspace_id not in actor.workspaces or (write and not actor.writable):
            raise CatalogError('FORBIDDEN', '无权访问此项目或执行写入')
        workspace = self.catalog.get(workspace_id)
        if workspace['status'] != 'active':
            raise CatalogError('WORKSPACE_PAUSED', '项目已暂停')
        return workspace

    def owned(self, actor, kind, record_id, workspace_id=None):
        record = self.store.get(kind, record_id)
        self.scope(actor, record['workspace_id'])
        if record.get('owner') != actor.id or (workspace_id and record['workspace_id'] != workspace_id):
            raise CatalogError('FORBIDDEN', '会话或引用不属于当前主体与项目')
        return record

    def start(self, actor, workspace_id, intent, topic=''):
        from memory_center.platform.work_context import snapshot
        workspace = self.scope(actor, workspace_id, True)
        return self.store.create('session', {'initial_state': snapshot(self.store, workspace),
                                             'workspace_id': workspace_id, 'owner': actor.id,
                                             'intent': intent[:2000], 'status': 'active', 'events': [],
                                             **({'topic': topic} if topic else {})})

    def close(self, actor, session_id, outcome, next_step=''):
        session = self.owned(actor, 'session', session_id)
        self.scope(actor, session['workspace_id'], True)
        if session['status'] != 'active':
            raise CatalogError('SESSION_CLOSED', '会话已结束')
        from memory_center.platform.work_context import changes, snapshot
        if len(next_step) > 500:
            raise CatalogError('PERSONAL_INVALID', '下一步最多 500 字')
        end = snapshot(self.store, self.catalog.get(session['workspace_id']))
        return self.store.update('session', session_id, {
            'status': 'closed', 'outcome': outcome[:4000], 'closed_at': now(),
            'final_state': end, 'follow_up': next_step.strip(),
            'observed_changes': changes(self.store, session.get('initial_state', end), end),
        }, session['revision'])

    def reference(self, actor, workspace_id, result):
        return self.store.create('ref', {'id': identity('ref'), 'workspace_id': workspace_id,
                                        'owner': actor.id, 'evidence': result})['id']
