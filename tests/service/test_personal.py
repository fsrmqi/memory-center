"""6.0 个人空间的真实 MCP、管理接口及兼容回归。"""
import os
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from memory_center.platform.personal import PERSONAL_TOOLS
from memory_center.service.app import create_service_app
from memory_center.service.config import ServiceConfig
from tests.service.test_platform import call, mcp_connect


def invoke(client, headers, tool, action, **fields):
    return call(client, headers, tool, {'request': dict(action=action, **fields)})


@pytest.fixture(params=['sqlite', 'postgres'])
def personal_database(request):
    if request.param == 'sqlite':
        yield ''
        return
    from memory_center.platform.database import pg_connect
    url = os.environ.get('MEMORY_CENTER_TEST_DATABASE_URL')
    if not url:
        pytest.skip('需要隔离 PostgreSQL 验证数据库')
    schema = 'mc_personal_' + uuid4().hex
    with pg_connect(url) as db:
        db.execute('CREATE SCHEMA ' + schema)
    try:
        yield url + ('&' if '?' in url else '?') + urlencode({'options': '-csearch_path=' + schema + ',public'})
    finally:
        with pg_connect(url) as db:
            db.execute('DROP SCHEMA ' + schema + ' CASCADE')


def test_personal_capture_permissions_and_restart(tmp_path, personal_database):
    config = ServiceConfig(tmp_path / 'data', auth_mode='token', database_url=personal_database)
    with TestClient(create_service_app(config), base_url='http://localhost') as client:
        admin = {'Authorization': 'Bearer ' + (config.data_dir / 'admin-token').read_text()}
        tokens = {}
        for scope in ('read', 'write'):
            response = client.post('/api/v1/credentials', headers=admin,
                                   json={'name': scope, 'workspace_ids': [], 'personal': scope})
            assert response.status_code == 201, response.text
            tokens[scope] = response.json()['token']
        project = tmp_path / 'project'
        project.mkdir()
        (project / 'pyproject.toml').write_text('[project]\nname="sample"')
        created = client.post('/api/v1/workspaces', headers=admin, json={'name': 'Demo', 'root': str(project)})
        project_id = created.json()['workspace_id']
        project_token = client.post('/api/v1/credentials', headers=admin,
                                    json={'name': 'project', 'workspace_ids': [project_id], 'writable': True}).json()['token']
        readers = {name: mcp_connect(client, token) for name, token in {**tokens, 'project': project_token}.items()}
        reader, writer, project_headers = [readers[key] for key in ('read', 'write', 'project')]
        tools = client.post('/mcp', headers=project_headers,
                            json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}).json()['result']['tools']
        assert not PERSONAL_TOOLS.intersection(item['name'] for item in tools)
        fields = {'content': '中文随手记', 'tags': ['计划'], 'idempotency_key': 'same',
                  'occurred_at': '2026-11-30T09:00:00+08:00'}
        assert invoke(client, reader, 'assistant_record', 'capture', **fields)['isError']
        saved = invoke(client, writer, 'assistant_record', 'capture', **fields)['structuredContent']
        assert invoke(client, writer, 'assistant_record', 'capture', **fields)['structuredContent'] == saved
        assert invoke(client, writer, 'assistant_record', 'capture', **dict(fields, content='冲突'))['isError']
        assert invoke(client, project_headers, 'assistant_record', 'read', record_id=saved['id'])['isError']
        assert invoke(client, reader, 'assistant_record', 'search', tag='计划')['structuredContent']['items'] == [saved]
        assert saved['occurred_at'] == '2026-11-30T01:00:00.000000+00:00'
        assert invoke(client, writer, 'assistant_record', 'link', record_id=saved['id'], revision=1,
                      workspace_id=project_id)['isError']
        linked = client.post('/api/v1/personal/records', headers=admin, json={
            'action': 'link', 'record_id': saved['id'], 'revision': 1, 'workspace_id': project_id})
        assert linked.status_code == 200
        assert invoke(client, reader, 'assistant_record', 'read', record_id=saved['id'])['structuredContent']['projects'] == []
        assert invoke(client, writer, 'assistant_record', 'archive', record_id=saved['id'], revision=1)['isError']
        archived = invoke(client, writer, 'assistant_record', 'archive', record_id=saved['id'], revision=2)['structuredContent']
        assert archived['state'] == 'archived'
        assert not invoke(client, reader, 'assistant_record', 'search')['structuredContent']['items']
        assert invoke(client, writer, 'assistant_record', 'restore', record_id=saved['id'], revision=3)['structuredContent']['state'] == 'active'

    with TestClient(create_service_app(config), base_url='http://localhost') as client:
        restored = invoke(client, mcp_connect(client, tokens['read']), 'assistant_record', 'read', record_id=saved['id'])
        assert restored['structuredContent']['revision'] == 4


def test_review_and_candidate_publish(tmp_path, personal_database):
    config = ServiceConfig(tmp_path / 'data', database_url=personal_database)
    with TestClient(create_service_app(config), base_url='http://localhost') as client:
        headers = mcp_connect(client)
        def record(content, occurred_at):
            return invoke(client, headers, 'assistant_record', 'capture', content=content,
                          occurred_at=occurred_at)['structuredContent']
        early = record('第一条', '2026-11-30T00:00:00+08:00')
        record('下一天边界', '2026-12-01T00:00:00+08:00')
        late = record('第二条', '2026-11-30T23:59:59+08:00')
        period = {'start': '2026-11-30', 'end': '2026-12-01', 'timezone': 'Asia/Shanghai'}
        collect = invoke(client, headers, 'assistant_review', 'collect', limit=1, **period)['structuredContent']
        assert [i['id'] for i in collect['items']] == [late['id']]
        assert collect['coverage'] == 'partial'
        second = invoke(client, headers, 'assistant_review', 'collect', cursor=collect['next_cursor'], **period)['structuredContent']
        assert [i['id'] for i in second['items']] == [early['id']]
        assert not second['next_cursor']
        sources = [{'id': early['id'], 'revision': 1}]
        review = invoke(client, headers, 'assistant_review', 'save', summary='已记录两项', sources=sources, **period)['structuredContent']
        item = invoke(client, headers, 'assistant_candidate', 'create', title='个人测试经验', content='先核对输入',
                      applicability='测试', sources=sources)['structuredContent']
        decision = {'candidate_id': item['id'], 'revision': 1}
        assert invoke(client, headers, 'assistant_candidate', 'publish', **decision)['isError']
        preview = invoke(client, headers, 'assistant_candidate', 'preview', **decision)['structuredContent']
        target = config.data_dir / 'governance/wiki' / preview['publication_preview']['path']
        assert not target.exists()
        confirm = {'confirmation_token': preview['confirmation_token'], **decision}
        result = invoke(client, headers, 'assistant_candidate', 'publish', **confirm)['structuredContent']
        assert result['state'] == 'published'
        assert Path(target).is_file() and early['id'] in target.read_text()
        assert invoke(client, headers, 'assistant_candidate', 'publish', **confirm)['structuredContent'] == result
        invoke(client, headers, 'assistant_record', 'update', record_id=early['id'], revision=1, content='修订')
        loaded = invoke(client, headers, 'assistant_review', 'read', review_id=review['id'])['structuredContent']
        assert loaded['sources'][0]['changed']


def test_upgrade_existing_platform_and_restore(tmp_path, personal_database):
    from memory_center.platform.database import Database
    from memory_center.platform.store import PlatformStore
    from memory_center.service.maintenance import backup, restore

    data = tmp_path / 'v5'
    old = Database(data, personal_database)
    old.initialize()
    store = PlatformStore(old)
    prior = store.create('memory', {'workspace_id': 'ws_example', 'content': '旧版事实', 'status': 'confirmed'})
    with old.connection() as db:
        if personal_database:
            assert db.execute("SELECT to_regclass('personal_records')").fetchone()[0] is None
        else:
            assert db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='personal_records'").fetchone()[0] == 0
    config = ServiceConfig(data, database_url=personal_database)
    with TestClient(create_service_app(config), base_url='http://localhost') as client:
        response = client.post('/api/v1/personal/records', json={'action': 'capture', 'content': '新版记录'})
        assert response.status_code == 200
        identifier = response.json()['id']
    if not personal_database:
        snapshot = tmp_path / 'upgrade.tar.gz'
        backup(data, snapshot)
        restored = tmp_path / 'restored'
        restore(snapshot, restored)
        config = ServiceConfig(restored)
    with TestClient(create_service_app(config), base_url='http://localhost') as client:
        actor = mcp_connect(client)
        result = invoke(client, actor, 'assistant_record', 'read', record_id=identifier)
        assert result['structuredContent']['content'] == '新版记录'
        assert client.app.state.platform.store.get('memory', prior['id']) == prior


def test_project_review_stays_scoped_and_export_omits_it(tmp_path, personal_database):
    config = ServiceConfig(tmp_path / 'data', auth_mode='token', database_url=personal_database)
    root = tmp_path / 'project'
    root.mkdir()
    (root / 'pyproject.toml').write_text('[project]\nname="demo"')
    with TestClient(create_service_app(config), base_url='http://localhost') as client:
        admin = {'Authorization': 'Bearer ' + (config.data_dir / 'admin-token').read_text()}
        project = client.post('/api/v1/workspaces', headers=admin, json={'name': 'Demo', 'root': str(root)}).json()
        wid = project['workspace_id']
        owner = client.post('/api/v1/credentials', headers=admin, json={
            'name': 'Owner', 'workspace_ids': [wid], 'personal': 'write', 'writable': True}).json()['token']
        reader = client.post('/api/v1/credentials', headers=admin, json={
            'name': 'Reader', 'workspace_ids': [wid], 'personal': 'read'}).json()['token']
        owner, reader = mcp_connect(client, owner), mcp_connect(client, reader)
        start = call(client, owner, 'mc_start', {'workspace_id': wid, 'intent': '验证项目回顾'})['structuredContent']
        task = call(client, owner, 'mc_close', {'session_id': start['id'], 'outcome': '已完成'})['structuredContent']
        dates = {'start': '2000-01-01', 'end': '2100-01-01', 'timezone': 'UTC'}
        materials = invoke(client, owner, 'assistant_review', 'collect', project_task_ids=[task['id']], **dates)
        assert materials['structuredContent']['project_tasks'][0]['id'] == task['id']
        saved = invoke(client, owner, 'assistant_review', 'save', summary='项目任务摘要', sources=[{
            'id': task['id'], 'revision': task['revision'], 'kind': 'project_task'}], **dates)['structuredContent']
        assert not invoke(client, owner, 'assistant_review', 'read', review_id=saved['id']).get('isError')
        assert invoke(client, reader, 'assistant_review', 'read', review_id=saved['id'])['isError']
        assert client.get('/api/v1/personal/export', headers=admin).json()['reviews'] == []
        assert client.post(f'/api/v1/workspaces/{wid}/pause', headers=admin,
                           json={'revision': project['revision']}).status_code == 200
        assert invoke(client, owner, 'assistant_review', 'read', review_id=saved['id'])['isError']


def test_admin_record_pages_filter_and_clamp_without_changing_cursor(tmp_path, personal_database):
    config = ServiceConfig(tmp_path / 'data', auth_mode='token', database_url=personal_database)
    with TestClient(create_service_app(config), base_url='http://localhost') as client:
        admin = {'Authorization': 'Bearer ' + (config.data_dir / 'admin-token').read_text()}
        endpoint = '/api/v1/personal/records'

        def request(action, **fields):
            response = client.post(endpoint, headers=admin, json={'action': action, **fields})
            assert response.status_code == 200, response.text
            return response.json()

        def page(**fields):
            response = client.post(endpoint + '/page', headers=admin, json=fields)
            assert response.status_code == 200, response.text
            return response.json()

        assert client.post(endpoint + '/page', json={}).status_code == 401
        items = [request('capture', content=f'记录 {i:02d}'+(' %下划线_' if i == 11 else ''),
                         occurred_at=f'2026-11-30T09:{i:02d}:00+08:00') for i in range(11, 23)]
        first = page()
        assert (first['page'], first['pages'], first['total'], first['page_size']) == (1, 2, 12, 10)
        assert [item['id'] for item in first['items']] == [item['id'] for item in reversed(items[2:])]
        last = page(page=50)
        assert (last['page'], last['total']) == (2, 12)
        assert [item['id'] for item in last['items']] == [items[1]['id'], items[0]['id']]
        assert len(page(page_size=20)['items']) == 12
        assert page(query='%下划线_')['items'] == [items[0]]
        empty = page(query='无匹配', page=5)
        assert (empty['page'], empty['pages'], empty['total'], empty['items']) == (1, 1, 0, [])
        cursor = request('search', limit=10)
        assert set(cursor) == {'items', 'next_cursor'}
        assert request('search', limit=10, cursor=cursor['next_cursor'])['items'] == last['items']

        for item in items[:2]:
            request('archive', record_id=item['id'], revision=item['revision'])
        remaining = page(page=2)
        assert (remaining['page'], remaining['pages'], remaining['total']) == (1, 1, 10)
        assert page(state='archived')['total'] == 2


def test_todo_keeps_record_source_and_supports_follow_up(tmp_path, personal_database):
    config = ServiceConfig(tmp_path / 'data', auth_mode='token', database_url=personal_database)
    with TestClient(create_service_app(config), base_url='http://localhost') as client:
        admin = {'Authorization': 'Bearer ' + (config.data_dir / 'admin-token').read_text()}
        credentials = {}
        for scope in ('read', 'write'):
            response = client.post('/api/v1/credentials', headers=admin,
                                   json={'name': scope, 'workspace_ids': [], 'personal': scope})
            credentials[scope] = mcp_connect(client, response.json()['token'])
        writer, reader = credentials['write'], credentials['read']
        record = invoke(client, writer, 'assistant_record', 'capture', content='跟进发布事宜')['structuredContent']
        source = {'id': record['id'], 'revision': record['revision']}
        fields = dict(title='跟进发布事宜', due_at='2026-12-04T15:00:00+08:00', source=source,
                      idempotency_key='publish-follow-up')
        assert invoke(client, reader, 'assistant_todo', 'create', **fields)['isError']
        assert invoke(client, writer, 'assistant_todo', 'create', **dict(fields, due_at='2026-12-04'))['isError']
        item = invoke(client, writer, 'assistant_todo', 'create', **fields)['structuredContent']
        assert item['source'] == source
        assert item['due_at'] == '2026-12-04T07:00:00.000000+00:00'
        assert invoke(client, writer, 'assistant_todo', 'create', **fields)['structuredContent'] == item
        assert invoke(client, writer, 'assistant_todo', 'create', **dict(fields, title='其他'))['isError']
        assert invoke(client, writer, 'assistant_todo', 'create',
                      **dict(fields, source=dict(source, revision=99), idempotency_key='stale'))['isError']
        other = invoke(client, writer, 'assistant_todo', 'create', title='无截止时间')['structuredContent']
        first = invoke(client, reader, 'assistant_todo', 'list', limit=1)['structuredContent']
        assert first['items'] == [item]
        second = invoke(client, reader, 'assistant_todo', 'list', cursor=first['next_cursor'])['structuredContent']
        assert second['items'] == [other]
        key = dict(todo_id=item['id'], revision=item['revision'])
        assert invoke(client, reader, 'assistant_todo', 'complete', **key)['isError']
        response = client.post('/api/v1/personal/todos', headers=admin,
                               json=dict(action='reschedule', due_at='2026-12-07T09:00:00+08:00', **key))
        assert response.status_code == 200
        updated = response.json()
        assert updated['due_at'] == '2026-12-07T01:00:00.000000+00:00'
        assert invoke(client, writer, 'assistant_todo', 'complete', **key)['isError']
        done = invoke(client, writer, 'assistant_todo', 'complete',
                      **dict(key, revision=updated['revision']))['structuredContent']
        assert done['state'] == 'done' and done['completed_at']
        assert invoke(client, reader, 'assistant_todo', 'list', state='done')['structuredContent']['items'] == [done]
        reopened = invoke(client, writer, 'assistant_todo', 'reopen',
                          **dict(key, revision=done['revision']))['structuredContent']
        assert reopened['state'] == 'open' and not reopened['completed_at']
        assert reopened['source'] == source
        exported = client.get('/api/v1/personal/export', headers=admin).json()
        assert reopened in exported['todos']

    with TestClient(create_service_app(config), base_url='http://localhost') as client:
        todos = client.post('/api/v1/personal/todos', headers=admin, json={'action': 'list'}).json()
        assert reopened in todos['items']


def test_capture_follow_up_is_atomic_and_appears_in_review(tmp_path, personal_database, monkeypatch):
    from memory_center.platform import personal

    monkeypatch.setattr('memory_center.platform.personal.now', lambda: '2026-12-02T03:00:00+00:00')
    with TestClient(create_service_app(ServiceConfig(tmp_path / 'data', database_url=personal_database)),
                    base_url='http://localhost') as client:
        headers = mcp_connect(client)
        fields = dict(title='核对索引范围', record_content='先观察索引增长，下周一再决定范围。',
                      due_at='2026-12-07T09:00:00+08:00', idempotency_key='index-follow-up')
        assert invoke(client, headers, 'assistant_todo', 'create',
                      **dict(fields, due_at='2026-12-07'))['isError']
        identity = personal.identity

        def fail_todo_insert(kind):
            if kind == 'todo':
                raise RuntimeError('simulated failure after storing the original note')
            return identity(kind)

        with monkeypatch.context() as scoped:
            scoped.setattr(personal, 'identity', fail_todo_insert)
            assert invoke(client, headers, 'assistant_todo', 'create', **fields)['isError']
        before = invoke(client, headers, 'assistant_record', 'search')['structuredContent']
        assert before['items'] == []
        todo = invoke(client, headers, 'assistant_todo', 'create', **fields)['structuredContent']
        assert invoke(client, headers, 'assistant_todo', 'create', **fields)['structuredContent'] == todo
        assert invoke(client, headers, 'assistant_todo', 'create',
                      **dict(fields, record_content='修改后的原话'))['isError']
        assert invoke(client, headers, 'assistant_todo', 'create', **fields, source=todo['source'])['isError']
        records = invoke(client, headers, 'assistant_record', 'search')['structuredContent']['items']
        assert [record['content'] for record in records] == [fields['record_content']]
        assert todo['source'] == {'id': records[0]['id'], 'revision': 1}
        assert todo['source_excerpt'] == fields['record_content']
        invoke(client, headers, 'assistant_record', 'update', record_id=records[0]['id'], revision=1, content='新版本')
        listing = invoke(client, headers, 'assistant_todo', 'list', include_source=True)['structuredContent']
        assert listing['items'] == [dict(todo, source_changed=True)]

        window = dict(start='2026-11-30', end='2026-12-07', timezone='Asia/Shanghai')
        plain = invoke(client, headers, 'assistant_review', 'collect', **window)['structuredContent']
        assert 'follow_ups' not in plain
        follow_ups = invoke(client, headers, 'assistant_review', 'collect',
                            **window, include_follow_ups=True)['structuredContent']['follow_ups']
        assert follow_ups == {'open': [todo], 'done': [], 'coverage': 'complete'}
        done = invoke(client, headers, 'assistant_todo', 'complete', todo_id=todo['id'],
                      revision=todo['revision'])['structuredContent']
        after = client.post('/api/v1/personal/reviews', json=dict(action='collect', **window,
                                                                 include_follow_ups=True)).json()
        assert after['follow_ups'] == {'open': [], 'done': [done], 'coverage': 'complete'}
        outside = invoke(client, headers, 'assistant_review', 'collect', start='2026-12-03',
                         end='2026-12-07', timezone='Asia/Shanghai', include_follow_ups=True)['structuredContent']
        assert outside['follow_ups']['done'] == []
