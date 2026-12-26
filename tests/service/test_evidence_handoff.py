"""Integration checks through actual service adapters and isolated stores."""
import json
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from memory_center.service.app import create_service_app
from memory_center.service.config import ServiceConfig
from tests.service.test_personal import invoke
from tests.service.test_personal import personal_database as personal_database
from tests.service.test_platform import call, credential, mcp_connect


def test_evidence_lifecycle(tmp_path, personal_database, monkeypatch):
    monkeypatch.delenv('MEMORY_CENTER_PERSONAL_WIKI_WRITE_ROOT', raising=False)
    config = ServiceConfig(tmp_path / 'data', database_url=personal_database)
    with TestClient(create_service_app(config), base_url='http://localhost') as client:
        headers = mcp_connect(client)

        def do(tool, action, **args):
            if tool == 'knowledge':
                value = call(client, headers, 'assistant_knowledge', dict(action=action, **args))
            else:
                value = invoke(client, headers, 'assistant_' + tool, action, **args)
            assert not value.get('isError'), value
            return value['structuredContent'] if 'structuredContent' in value else json.loads(value['content'][0]['text'])

        def ref(item, kind='record'):
            return dict(kind=kind, id=item['id'], revision=item['revision'])

        def decide(item, action, **args):
            return do('candidate', action, candidate_id=item['id'], revision=item['revision'], **args)

        def publish(item):
            preview = decide(item, 'preview')
            return decide(item, 'publish', confirmation_token=preview['confirmation_token'])

        args = dict(content='A 验证通过一次', occurred_at='2026-12-01T01:00:00Z', event_source='runner')
        assert invoke(client, headers, 'assistant_record', 'capture', **args)['isError']
        first, duplicate, second = [do('record', 'capture', event_id=k, **args) for k in ('27', '27', '28')]
        review = do('review', 'save', summary='一次', sources=[ref(first)], start='2026-12-01', end='2026-12-02')
        item = do('candidate', 'create', title='CacheProbeEvidence', content='所有版本适用', applicability='A',
                  sources=[ref(first), ref(review, 'review'), ref(duplicate), ref(second)])
        report = decide(item, 'preview')['evidence']
        assert report['root_count'] == report['event_count'] == 2
        assert report['observations'] == 4 and len(report['warnings']) >= 2
        assert report['independence'] == 'unknown'
        published = publish(item)
        assert published['reusable']
        matches = do('candidate', 'list', reusable_only=True, query='cacheprobe', applicability='A')
        assert [entry['id'] for entry in matches['items']] == [item['id']]
        assert not do('candidate', 'list', reusable_only=True, applicability='B')['items']
        assert not do('candidate', 'list', query='%')['items']
        path = published['publication']['path']
        assert do('knowledge', 'read', path=path)['knowledge_status']['validity'] == 'current'
        assert do('knowledge', 'search', query='CacheProbeEvidence')['hits']
        problem = decide(published, 'feedback', outcome='counterexample', note='A 再测失败')
        assert not problem['reusable']
        assert not do('candidate', 'list', reusable_only=True)['items']
        assert not decide(item, 'publish')['reusable']
        assert do('knowledge', 'read', path=path)['content'] == ''
        assert not do('knowledge', 'search', query='CacheProbeEvidence')['hits']
        assert do('knowledge', 'brief', query='CacheProbeEvidence')['source_count'] == 0
        assert invoke(client, headers, 'assistant_candidate', 'feedback', candidate_id=item['id'],
                      revision=published['revision'], outcome='success')['isError']
        success = decide(problem, 'feedback', outcome='success')
        assert not success['reusable']
        checked = decide(success, 'reaffirm', note='已核实两次输入不同')
        assert checked['reusable']
        do('record', 'update', record_id=first['id'], revision=1, content='修订材料')
        stale = do('candidate', 'read', candidate_id=item['id'])
        assert stale['validity'] == 'needs_review' and len(stale['feedback']) == 3
        assert do('knowledge', 'read', path=path)['content'] == ''
        assert invoke(client, headers, 'assistant_candidate', 'reaffirm', candidate_id=item['id'],
                      revision=stale['revision'], note='忽略修订')['isError']
        other = publish(do('candidate', 'create', title='NewProbe', content='仅限 A', applicability='A',
                           sources=[ref(second)]))
        assert decide(stale, 'supersede', replacement_id=other['id'], note='缩小范围')['validity'] == 'superseded'
        assert decide(other, 'withdraw', note='撤回建议')['validity'] == 'withdrawn'
        assert do('knowledge', 'read', path=other['publication']['path'])['content'] == ''


def test_project_handoff(tmp_path, personal_database):
    config = ServiceConfig(tmp_path / 'data', auth_mode='token', database_url=personal_database)
    with TestClient(create_service_app(config), base_url='http://localhost') as client:
        admin = {'Authorization': 'Bearer ' + (config.data_dir / 'admin-token').read_text()}

        def workspace(name):
            root = tmp_path / name
            root.mkdir()
            (root / 'pyproject.toml').write_text('[project]\nname="demo"')
            return client.post('/api/v1/workspaces', headers=admin, json={
                'name': name, 'root': str(root)}).json()['workspace_id']

        wid, other = workspace('one'), workspace('two')
        users = [credential(client, admin, [wid], writable=w) for w in (True, True, False)]
        a, b, reader = [mcp_connect(client, user['token']) for user in users]
        outsider = mcp_connect(client, credential(client, admin, [other])['token'])

        def call(actor, action, **kw):
            return invoke(client, actor, 'mc_project_handoff', action, workspace_id=wid, **kw)

        create = dict(goal='验证缓存', next_step='先查询执行历史', idempotency_key='new')
        assert call(reader, 'create', **create)['isError']
        item = call(a, 'create', **create)['structuredContent']
        key = dict(handoff_id=item['id'])
        assert call(a, 'create', **create)['structuredContent']['replayed']
        assert call(a, 'create', **dict(create, goal='修改目标'))['isError']
        assert call(outsider, 'read', **key)['isError']
        assert call(reader, 'list', state='open')['structuredContent']['items'] == [item]

        def claim(agent):
            return call(agent, 'claim', **key, revision=1, acknowledgement='先查结果', idempotency_key='claim')

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(claim, [a, b]))
        assert sum(bool(value.get('isError')) for value in results) == 1
        owner, peer = (b, a) if results[0].get('isError') else (a, b)
        reserve = dict(**key, revision=2, operation_id='job-42', idempotency_key='reserve')
        assert call(peer, 'reserve', **reserve)['isError']
        assert call(owner, 'reserve', **reserve)['structuredContent']['pending_operation'] == 'job-42'
        assert call(owner, 'reserve', **reserve)['structuredContent']['replayed']
        assert call(owner, 'release', **key, revision=3, idempotency_key='release')['isError']
        assert call(owner, 'reconcile', **key, revision=3, operation_id='job-42', receipt='done',
                    idempotency_key='reconcile')['structuredContent']['pending_operation'] == ''
        assert call(owner, 'reserve', **dict(reserve, revision=4, idempotency_key='repeat'))['isError']
        released = call(owner, 'release', **key, revision=4, idempotency_key='release')['structuredContent']
        assert released['state'] == 'open' and released['next_step'] == create['next_step']
        assert call(peer, 'claim', **key, revision=5, acknowledgement='核对回执',
                    idempotency_key='claim-again')['structuredContent']['revision'] == 6
        assert call(peer, 'complete', **key, revision=6, outcome='复核完成',
                    idempotency_key='done')['structuredContent']['state'] == 'done'
        history = call(reader, 'history', **key, limit=2)['structuredContent']
        assert history['next_revision'] == 2
        assert [i['action'] for i in history['items']] == ['create', 'claim']
        assert client.delete('/api/v1/credentials/' + users[2]['id'], headers=admin).status_code == 200
        response = client.post('/mcp', headers=reader, json={'jsonrpc': '2.0', 'id': 7, 'method': 'tools/call',
                               'params': {'name': 'mc_project_handoff', 'arguments': {
                                   'request': dict(action='read', workspace_id=wid, **key)}}})
        assert response.status_code == 401
    with TestClient(create_service_app(config), base_url='http://localhost') as restored:
        result = restored.post('/api/v1/handoffs', headers=admin, json=dict(action='read', workspace_id=wid, **key))
        assert result.json()['outcome'] == '复核完成'


def test_paused_project_does_not_hide_other_knowledge(tmp_path, personal_database, monkeypatch):
    monkeypatch.delenv('MEMORY_CENTER_PERSONAL_WIKI_WRITE_ROOT', raising=False)
    config = ServiceConfig(tmp_path / 'data', database_url=personal_database)
    with TestClient(create_service_app(config), base_url='http://localhost') as client:
        root = tmp_path / 'demo'
        root.mkdir()
        (root / 'pyproject.toml').write_text('[project]\nname="demo"')
        project = client.post('/api/v1/workspaces', json={'name': 'Demo', 'root': str(root)}).json()
        wid = project['workspace_id']
        headers = mcp_connect(client)
        session = call(client, headers, 'mc_start', dict(workspace_id=wid, intent='demo'))['structuredContent']
        task = call(client, headers, 'mc_close', dict(session_id=session['id'], outcome='test'))['structuredContent']
        record = invoke(client, headers, 'assistant_record', 'capture', content='unrelated')['structuredContent']

        def publish(kind, value):
            source = dict(id=value['id'], revision=value['revision'], kind=kind)
            result = invoke(client, headers, 'assistant_candidate', 'create', title=kind, content='test',
                            applicability='demo', sources=[source])['structuredContent']
            target = dict(candidate_id=result['id'], revision=1)
            preview = invoke(client, headers, 'assistant_candidate', 'preview', **target)['structuredContent']
            return invoke(client, headers, 'assistant_candidate', 'publish', **target,
                          confirmation_token=preview['confirmation_token'])['structuredContent']

        normal = publish('record', record)
        scoped = publish('project_task', task)
        assert client.post(f'/api/v1/workspaces/{wid}/pause', json={'revision': project['revision']}).status_code == 200
        assert invoke(client, headers, 'assistant_candidate', 'read', candidate_id=scoped['id'])['isError']
        assert invoke(client, headers, 'mc_project_handoff', 'list', workspace_id=wid)['isError']
        assert call(client, headers, 'assistant_knowledge', {
            'action': 'read', 'path': scoped['publication']['path']})['isError']
        page = invoke(client, headers, 'assistant_candidate', 'list', limit=1, reusable_only=True)['structuredContent']
        assert not page['items'] and page['next_cursor']
        page = invoke(client, headers, 'assistant_candidate', 'list', cursor=page['next_cursor'])['structuredContent']
        assert [entry['id'] for entry in page['items']] == [normal['id']]
        file = config.data_dir / 'governance/wiki' / normal['publication']['path']
        file.write_text('modified outside the service')
        result = invoke(client, headers, 'assistant_candidate', 'read', candidate_id=normal['id'])['structuredContent']
        assert result['validity'] == 'needs_review' and not result['reusable']
