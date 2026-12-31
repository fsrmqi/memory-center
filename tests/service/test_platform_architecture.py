"""Tests for 6.0.0b40 architectural upgrades: retention, async SSE, CAS, SCIP, retrieval, IR metrics, priority."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from memory_center.core.foundation.catalog import CatalogError
from memory_center.platform.cas import cas_key
from memory_center.platform.evaluation import _rank_metrics
from memory_center.platform.events import EventHub, aiter_sse, format_sse
from memory_center.platform.jobs import IndexLimits, scan_source_files
from memory_center.platform.jobs_scan import is_generated_artifact_name, is_ignored_dir_name
from memory_center.platform.overview import letter_priority
from memory_center.platform.retrieval import split_identifier_parts, tokens
from memory_center.platform.scip_import import import_scip_index, query_scip_facts
from tests.service.test_platform import service  # noqa: F401


def test_cas_key_is_deterministic_and_sensitive_to_parser_and_config():
    k1 = cas_key('abc', 'java-1', {'exclude': ['a', 'b']})
    k2 = cas_key('abc', 'java-1', {'exclude': ['a', 'b']})
    k3 = cas_key('abc', 'java-2', {'exclude': ['a', 'b']})
    k4 = cas_key('abc', 'java-1', {'exclude': ['a']})
    assert k1 == k2
    assert k1 != k3
    assert k1 != k4


def test_identifier_subtokenization_matches_camel_and_snake_case():
    assert split_identifier_parts('getUserById') == ['get', 'user', 'by', 'id']
    assert split_identifier_parts('order_service_impl') == ['order', 'service', 'impl']
    toks = tokens('public void getUserById() { check_auth_token(); // 用户登录 }')
    assert 'getuserbyid' in toks
    assert 'user' in toks
    assert 'auth' in toks
    assert 'token' in toks
    assert '用户' in toks


def test_rank_metrics_compute_mrr_and_ndcg():
    rr, ndcg = _rank_metrics(['a', 'b', 'c'], {'b', 'd'})
    assert rr == 0.5
    assert 0.3 < ndcg < 0.7
    rr_top, ndcg_top = _rank_metrics(['x', 'y'], {'x', 'y'})
    assert rr_top == 1.0 and ndcg_top == 1.0


def test_letter_priority_surfaces_conflicts_and_stale_reviews():
    plain = {'title': 'note', 'content': 'ordinary observation'}
    conflict = {'title': '缓存策略冲突', 'content': '与现有规范矛盾', 'review_reason': 'code_changed'}
    decision = {'title': '规范', 'content': '必须先验证再发布', 'refs': ['r1']}
    assert letter_priority(conflict) > letter_priority(decision) > letter_priority(plain)


def test_event_hub_async_drop_oldest_and_sse_format():
    async def scenario():
        hub = EventHub(max_subscribers=2, queue_size=2)
        loop = asyncio.get_running_loop()
        sub = hub.subscribe_async(loop)
        assert sub is not None
        hub.publish('trace.finished', {'id': '1'})
        hub.publish('trace.finished', {'id': '2'})
        hub.publish('trace.finished', {'id': '3'})
        await asyncio.sleep(0)
        _, q = sub
        first = q.get_nowait()
        second = q.get_nowait()
        assert first['data']['id'] == '2'
        assert second['data']['id'] == '3'
        rendered = format_sse(second)
        assert 'event: trace.finished' in rendered
        assert '"id": "3"' in rendered
        hub.unsubscribe_async(sub)
        assert hub.subscriber_count == 0

        stream = aiter_sse(hub, heartbeat_seconds=1.0)
        connected = await stream.__anext__()
        assert 'event: connected' in connected
        hub.publish('job.updated', {'job_id': 'j1'})
        pushed = await stream.__anext__()
        assert 'event: job.updated' in pushed
        await stream.aclose()
        assert hub.subscriber_count == 0

    asyncio.run(scenario())


def test_scip_import_and_query_roundtrip(tmp_path):
    payload = {
        'tool': {'name': 'scip-java', 'version': '0.10.0'},
        'documents': [
            {
                'relative_path': 'src/App.java',
                'language': 'java',
                'symbols': [
                    {'symbol': 'com/example/App#run().', 'display_name': 'run', 'kind': 'method', 'line': 10},
                    {'symbol': 'com/example/Helper#call().', 'display_name': 'call', 'kind': 'method', 'line': 20},
                ],
                'occurrences': [
                    {
                        'symbol': 'com/example/Helper#call().',
                        'enclosing_symbol': 'com/example/App#run().',
                        'line': 12,
                        'roles': ['reference'],
                    }
                ],
            }
        ],
    }
    res = import_scip_index(tmp_path, 'ws_demo', payload)
    assert res['symbols'] == 2 and res['references'] == 1 and res['confidence'] == 1.0
    found = query_scip_facts(tmp_path, 'ws_demo', 'call')
    assert found and len(found['callers']) == 1
    assert found['callers'][0]['source'] == 'com/example/App#run().'
    with pytest.raises(CatalogError):
        import_scip_index(tmp_path, 'ws_demo', {'documents': [{'relative_path': '../escape.java'}]})


def test_retention_registry_api_scip_route_and_jobs_scan_reexport(service, tmp_path):  # noqa: F811
    client, headers, platform, spaces = service
    ws_id = spaces[0]['workspace_id']
    summary = client.get('/api/v1/retention', headers=headers).json()
    names = {p['name'] for p in summary['policies']}
    assert {'mcp_calls', 'jobs_history', 'audit_log', 'chunk_indexes'} <= names
    old_ts = (datetime.now(timezone.utc) - timedelta(days=120)).isoformat()
    with platform.store.db.connection(True) as db:
        db.execute(
            "INSERT INTO records VALUES('job_old','job',?,'',?,?)",
            (ws_id, '{"id":"job_old","status":"succeeded"}', old_ts),
        )
        db.execute(
            "INSERT INTO records VALUES('audit_old','audit',?,'admin',?,?)",
            (ws_id, '{"id":"audit_old","action":"demo"}', old_ts),
        )
    pruned = client.post('/api/v1/retention/prune', headers=headers, json={}).json()
    assert pruned['results']['jobs_history']['removed'] >= 1
    assert pruned['results']['audit_log']['removed'] >= 1

    # SCIP HTTP endpoint rejects malformed JSON cleanly and accepts valid payloads.
    bad = client.post(
        f'/api/v1/workspaces/{ws_id}/import-scip',
        headers={**headers, 'Content-Type': 'application/json'},
        content='{invalid-json',
    )
    assert bad.status_code in (400, 422)
    good = client.post(
        f'/api/v1/workspaces/{ws_id}/import-scip',
        headers=headers,
        json={'tool': {'name': 'scip-java'}, 'documents': []},
    )
    assert good.status_code == 200 and good.json()['confidence'] == 1.0

    scan_dir = tmp_path / 'scan_check'
    scan_dir.mkdir()
    (scan_dir / 'Main.java').write_text('class Main {}')
    (scan_dir / 'bundle.min.js').write_text('var a=1;')
    assert is_ignored_dir_name('node_modules')
    assert is_generated_artifact_name('bundle.min.js')
    files = scan_source_files(scan_dir, IndexLimits())
    assert [f.name for f in files] == ['Main.java']
