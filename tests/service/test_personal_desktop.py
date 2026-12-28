"""Desktop reads must preserve project scope, pagination and candidate visibility."""

from tests.service.test_platform import service as service


def test_overview_and_sync_preserve_scope(service):
    client, admin, platform, spaces = service
    a, b = [item['workspace_id'] for item in spaces]
    for i in range(7):
        platform.knowledge.memory('admin', a, f'pending {i}')
    platform.knowledge.memory('admin', a, 'confirmed', confirmed=True)
    platform.knowledge.memory('admin', b, 'hidden')
    for scope, state in [(a, 'active'), (a, 'deleted'), ('linked', 'active'), ('linked', 'deleted')]:
        platform.store.create('wiki', dict(workspace_id=scope, status=state))
    platform.store.create('wiki_source', dict(id='linked', name='wiki', status='active', workspace_ids=[a]))
    assert client.post(f'/api/v1/workspaces/{b}/pause', headers=admin,
                       json={'revision': spaces[1]['revision']}).is_success
    body = dict(workspace_ids=[a, a, b])
    for path in ['/api/v1/overview', '/api/v1/sync-status']:
        assert client.post(path, json=body).status_code in (401, 403)
        assert client.post(path, headers=admin, json={'workspace_ids': [a]*501}).status_code == 422
    data = client.post('/api/v1/overview', headers=admin, json=body).json()
    assert set(data['projects']) == {a}
    project = data['projects'][a]
    assert (project['wikiCount'], project['memoryCount'], project['pendingCount']) == (2, 1, 7)
    expected = platform.knowledge.list_page(a, 'memory', page_size=5, status='pending')
    assert [r['id'] for r in project['letters']] == [r['id'] for r in expected['items']]
    assert set(project['letters'][0]) == {'id', 'content', 'title', 'revision'}
    sync = client.post('/api/v1/sync-status', headers=admin, json=body).json()
    assert sync == {a: platform.jobs.source_sync.state(a), b: None}


def test_overview_trace_metadata_and_sessions_endpoint(service):
    client, admin, platform, spaces = service
    ws_id = spaces[0]['workspace_id']
    actor = platform.administrator()

    # Record a trace and verify overview carries client, status, started_at
    trace = platform.call_traces.begin('mc_lookup', {'workspace_id': ws_id}, {'actor': 'admin', 'client': 'Codex'})
    platform.call_traces.finish(trace, 'succeeded', 0.012)
    overview = client.post('/api/v1/overview', headers=admin, json={'workspace_ids': [ws_id]}).json()
    assert overview['traces'][0]['tool'] == 'mc_lookup'
    assert overview['traces'][0]['workspace_id'] == ws_id
    assert overview['traces'][0]['client'] == 'Codex'
    assert overview['traces'][0]['status'] == 'succeeded'
    assert overview['traces'][0]['started_at']

    # Unauthenticated requests to /sessions must be rejected
    assert client.get('/api/v1/sessions').status_code in (401, 403)

    # Create, checkpoint, and close a delivery session; verify /sessions pagination & filters
    from memory_center.platform.continuity import checkpoint, start_session
    started = start_session(platform, actor, ws_id, '重构支付回调幂等校验', 'payment-v2')
    updated = checkpoint(platform, actor, started['id'], '已完成幂等键落库与单测', '补充网关集成回归', started['revision'])
    active_list = client.get(f'/api/v1/sessions?workspace_id={ws_id}&status=active', headers=admin).json()
    assert active_list['total'] == 1
    assert active_list['items'][0]['id'] == started['id']
    assert active_list['items'][0]['progress'] == '已完成幂等键落库与单测'
    assert active_list['items'][0]['next_step'] == '补充网关集成回归'
    assert active_list['items'][0]['topic'] == 'payment-v2'

    platform.access.close(actor, started['id'], '网关与回调回归全部通过', '上线后观察告警指标')
    closed_list = client.get(f'/api/v1/sessions?workspace_id={ws_id}&status=closed', headers=admin).json()
    assert closed_list['total'] == 1
    item = closed_list['items'][0]
    assert item['status'] == 'closed'
    assert item['outcome'] == '网关与回调回归全部通过'
    assert item['follow_up'] == '上线后观察告警指标'
    assert item['revision'] == updated['revision'] + 1


def test_desktop_search_and_capture_retry(service):
    client, admin, platform, spaces = service

    def post(name, **body):
        response = client.post('/api/v1/personal/'+name, headers=admin, json=body)
        assert response.is_success, response.text
        return response.json()

    actor = platform.administrator()
    for i in range(3):
        args = dict(action='capture', content='needle' + str(i) * 400, idempotency_key=f'key-{i}')
        record = post('records', **args)
        assert post('records', **args)['id'] == record['id']
    platform.personal.create_todo(actor, 'needle todo', '', '', 'todo-key')
    params = dict(query='needle', sources=['record', 'todo', 'project'], workspace_id=spaces[0]['workspace_id'],
                  limit=3)
    old = post('search', **params)
    assert len(old['items'][0]['excerpt']) == 320
    assert old['sources']['todo'] == 'pending'
    params.update(limit=48, per_source=2, full_text=True)
    result = post('search', **params)
    assert [item['source_kind'] for item in result['items']] == ['record', 'record', 'todo']
    assert len(result['items'][0]['excerpt']) == 406
    assert result['sources'] == {'record': 'partial', 'todo': 'complete', 'project': 'unavailable'}
    more = post('search', cursor=result['next_cursor'], **params)
    assert len(more['items']) == 1 and not more['next_cursor']
    assert len({row['id'] for row in result['items'] + more['items']}) == 4
    archived = post('records', action='archive', record_id=record['id'], revision=record['revision'])
    assert archived['state'] == 'archived'


def test_keyword_cutoff_and_lazy_visibility(service, monkeypatch):
    _, _, platform, spaces = service
    if platform.store.db.url:
        return  # SQLite query-plan regression.
    workspace = spaces[0]
    key, actor = workspace['workspace_id'], platform.administrator()
    platform.store.create('index', dict(id=key, workspace_id=key, config_version=workspace['config_version'],
                                        generation='g', chunk_count=2500, avg_length=2))
    with platform.store.db.connection(True) as db:
        db.executemany('INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?)', [
            (f'c{i:05}', key, 'g', 'file', 'common rare' if i == 1 else 'common',
             '{"kind":"code","length":2}', '', '[]') for i in range(2500)])
        db.executemany('INSERT INTO chunk_terms VALUES(?,?,?,?,?)', [
            (f'c{i:05}', key, 'g', 'common', 1) for i in range(2500)])
        db.execute('INSERT INTO chunk_terms VALUES(?,?,?,?,?)', ('c00001', key, 'g', 'rare', 1))
    calls = []
    monkeypatch.setattr(platform.knowledge, 'active', lambda wid: calls.append(wid) or [])

    def hits(query):
        return platform.retrieval.search(workspace, actor, query, 'keyword')['items']

    assert not hits('absent')
    assert hits('rare')[0]['chunk_id'] == 'c00001'
    assert hits('common rare')[0]['chunk_id'] == 'c00001'
    assert not calls
    with platform.store.db.connection(True) as db:
        db.execute('UPDATE chunks SET metadata=? WHERE id=?', ('{"kind":"memory","source_revision":1}', 'c00001'))
    assert not hits('rare')
    assert calls == [key]
