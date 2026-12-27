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
