"""哈希增量、删除清理和发布失败时上一代保护。"""
import json
from pathlib import Path

from memory_center.platform.jobs import run_index
from memory_center.core.storage.workspace import WorkspaceStore
from memory_center.platform.incremental_index import plan_incremental, seed_facts
from tests.service.test_platform import service  # noqa: F401
from tests.service.test_project_embedding import settings


def build(platform, space):
    job = platform.store.create('job', {'workspace_id': space['workspace_id'], 'status': 'running',
                                      'config_version': space['config_version']})
    run_index(platform.store.db.data_dir, platform.store.db.url, space, job['id'], file_workers=0)
    result = platform.store.get('job', job['id'])
    assert result['status'] == 'succeeded', result
    return result, Path(platform.store.get('index', space['workspace_id'])['workspace_file']).parent


def test_cold_warm_delta_and_delete(service, monkeypatch):
    _, _, platform, spaces = service
    space = spaces[0]
    settings(platform, space['workspace_id'], 'off')
    import importlib
    jobs = importlib.import_module("memory_center.core.indexing.reindex")
    real = jobs.reindex_workspace
    calls = []
    def track(*args, **kwargs):
        calls.append(kwargs)
        return real(*args, **kwargs)
    monkeypatch.setattr(jobs, 'reindex_workspace', track)
    cold, first = build(platform, space)
    assert cold['incremental']['mode'] == 'full' and len(calls) == 1

    def stable_snapshot():
        import sqlite3
        from contextlib import closing

        # 两次都先写回已提交的 WAL 页，避免连接回收时的检查点被误判成旧代际被改写。
        graph = first / 'graph/graph.db'
        with closing(sqlite3.connect(graph.as_uri() + '?mode=rw', uri=True)) as connection:
            busy, pages, flushed = connection.execute('PRAGMA wal_checkpoint(FULL)').fetchone()
            assert not busy and pages == flushed
            return graph.read_bytes()

    snapshot = stable_snapshot()
    warm, second = build(platform, space)
    assert warm['incremental']['mode'] == 'unchanged' and len(calls) == 1
    assert warm['incremental'].get('fast_path') is True
    # 零拷贝快速通道直接复用上一代只读 graph.db，避免无变化时重复拷贝与全量重写。
    assert (first/'graph/graph.db').stat().st_ino == (second/'graph/graph.db').stat().st_ino
    root = Path(space['root'])
    source = root/'Entry.java'
    source.write_text('package demo; public class Entry { public void changed() {} }')
    delta, third = build(platform, space)
    assert delta['incremental']['mode'] == 'incremental' and delta['incremental']['modified_files'] == 1
    assert calls[-1]['resolve_all_relations'] is True
    symbols = WorkspaceStore(third/'workspace.yaml').read_json_prefer_backend('java-symbol-index.json', [])
    assert any(m == 'changed' for row in symbols for m in row.get('methods',[]))
    assert not any(m == 'hello' for row in symbols for m in row.get('methods',[]))
    source.unlink()
    deleted, fourth = build(platform, space)
    assert deleted['incremental']['deleted_files'] == 1
    assert WorkspaceStore(fourth/'workspace.yaml').read_json_prefer_backend('java-symbol-index.json', []) == []
    assert not any(row['path'].endswith('Entry.java') for row in WorkspaceStore(fourth/'workspace.yaml').read_json_prefer_backend('index-coverage.json', {})['files'])
    assert stable_snapshot() == snapshot


def test_manifest_scope_and_config_invalidation():
    old = {'schema': 1, 'config': 'same', 'files': {'a/X.java': {'hash': 'x', 'service': 'a'}, 'b/Y.java': {'hash': 'y', 'service': 'b'}}}
    new = json.loads(json.dumps(old));new['files']['a/X.java']['hash'] = 'changed'
    plan = plan_incremental(old, new, ['a','b'])
    assert plan['changed_services'] == ['a'] and plan['reused_services'] == ['b']
    new['files']['pom.xml'] = {'hash': 'shared', 'service': ''}
    assert plan_incremental(old, new, ['a','b'])['changed_services'] == ['a','b']
    new['config'] = 'different'
    assert plan_incremental(old, new, ['a','b'])['mode'] == 'full'


def test_service_level_config_invalidation_only_rebuilds_changed_service():
    from memory_center.platform.incremental_index import source_manifest

    ws_v1 = {'services': [
        {'service_id': 'a', 'path': 'a', 'type': 'java', 'exclude_paths': []},
        {'service_id': 'b', 'path': 'b', 'type': 'java', 'exclude_paths': []},
    ]}
    ws_v2 = {'services': [
        {'service_id': 'a', 'path': 'a', 'type': 'spring-boot-service', 'exclude_paths': []},
        {'service_id': 'b', 'path': 'b', 'type': 'java', 'exclude_paths': []},
    ]}
    root = Path('/repo')
    digests = {str(root / 'a' / 'X.java'): 'x', str(root / 'b' / 'Y.java'): 'y'}
    owned = {'a': [str(root / 'a' / 'X.java')], 'b': [str(root / 'b' / 'Y.java')]}
    m1 = source_manifest(root, ws_v1, digests, owned)
    m2 = source_manifest(root, ws_v2, digests, owned)
    plan = plan_incremental(m1, m2, ['a', 'b'])
    assert plan['mode'] == 'incremental'
    assert plan['changed_services'] == ['a']
    assert plan['reused_services'] == ['b']

    # Adding a new service only rebuilds the new service, reusing existing ones.
    ws_v3 = {'services': [*ws_v1['services'], {'service_id': 'c', 'path': 'c', 'type': 'java', 'exclude_paths': []}]}
    m3 = source_manifest(root, ws_v3, digests, owned)
    plan_add = plan_incremental(m1, m3, ['a', 'b', 'c'])
    assert plan_add['mode'] == 'incremental'
    assert plan_add['changed_services'] == ['c']
    assert plan_add['reused_services'] == ['a', 'b']

    # Removing a service conservatively falls back to full rebuild.
    ws_removed = {'services': [ws_v1['services'][0]]}
    m_rem = source_manifest(root, ws_removed, digests, {'a': [str(root / 'a' / 'X.java')]})
    assert plan_incremental(m1, m_rem, ['a'])['mode'] == 'full'


def test_stat_cache_skips_reread_and_respects_racy_window(tmp_path):
    """stat-cache 命中且不在 racy 窗口内时不读盘；窗口内或大小变化时重新哈希。"""
    import hashlib
    import os
    import time

    from memory_center.platform.jobs import _RACY_WINDOW_NS, _digest_with_stat_cache

    f = tmp_path / 'Sample.java'
    f.write_text('class Sample {}', encoding='utf-8')
    real_digest = hashlib.sha256(b'class Sample {}').hexdigest()
    old_ns = time.time_ns() - (_RACY_WINDOW_NS * 10)
    os.utime(f, ns=(old_ns, old_ns))
    st = f.stat()

    # 1. 非 racy 窗口 + (mtime_ns, size) 命中：直接复用缓存哈希，不再读盘。
    fake_cache = {str(f): (st.st_mtime_ns, st.st_size, 'cached-digest')}
    digests, updated = _digest_with_stat_cache([f], fake_cache, now_ns=old_ns + _RACY_WINDOW_NS * 10)
    assert digests[str(f)] == 'cached-digest'
    assert updated[str(f)][2] == 'cached-digest'

    # 2. racy 窗口内：强制重新读盘计算真实哈希。
    digests_racy, updated_racy = _digest_with_stat_cache([f], fake_cache, now_ns=st.st_mtime_ns + 100)
    assert digests_racy[str(f)] == real_digest
    assert updated_racy[str(f)][2] == real_digest


def test_source_change_during_build_does_not_publish(service, monkeypatch):
    _, _, platform, spaces = service
    space = spaces[0];settings(platform, space['workspace_id'], 'off')
    _, original = build(platform, space)
    from memory_center.platform.embeddings import Embedder
    # 模型设置读取发生在解析以后，隔离地模拟解析期间源码变化。
    real = Embedder.__init__
    def mutate(self, *args, **kwargs):
        real(self, *args, **kwargs)
        (Path(space['root'])/'Entry.java').write_text('class Changed {}')
    monkeypatch.setattr(Embedder, '__init__', mutate)
    job = platform.store.create('job', {'workspace_id': space['workspace_id'], 'status': 'running', 'config_version': space['config_version']})
    run_index(platform.store.db.data_dir, platform.store.db.url, space, job['id'], file_workers=0)
    failed = platform.store.get('job', job['id'])
    assert failed['status'] == 'failed' and failed['error'] == 'SOURCE_CHANGED'
    assert Path(platform.store.get('index', space['workspace_id'])['workspace_file']).parent == original


def test_corrupt_manifest_falls_back_full(service):
    _, _, platform, spaces = service
    space = spaces[0];settings(platform, space['workspace_id'], 'off')
    _, directory = build(platform, space)
    manifest = json.loads((directory/'source-manifest.json').read_text())
    manifest['files']['../outside'] = {'hash':'x','service':''}
    (directory/'source-manifest.json').write_text(json.dumps(manifest))
    job, _ = build(platform, space)
    assert job['incremental']['mode'] == 'full'


def test_only_changed_service_parsed_and_global_graph_matches_cold(service, monkeypatch):
    _, _, platform, spaces = service
    space = spaces[0];root = Path(space['root'])
    for name in ('left','right'):
        folder=root/name;folder.mkdir()
        (folder/'Entry.java').write_text(f'package {name}; public class Entry {{ public void unchanged() {{}} }}')
    services=[{'service_id':name,'name':name,'path':name,'type':'java','exclude_paths':[]} for name in ('left','right')]
    space=platform.catalog.update(space['workspace_id'],space['revision'],services=services)
    settings(platform,space['workspace_id'],'off')
    build(platform,space)
    import importlib
    engine=importlib.import_module('memory_center.core.indexing.reindex');real=engine.reindex_workspace;seen=[]
    def track(*args, **kwargs):
        seen.append(kwargs['projects']);return real(*args,**kwargs)
    monkeypatch.setattr(engine,'reindex_workspace',track)
    (root/'left/Entry.java').write_text('package left; public class Entry { public void updated() {} }')
    task,delta=build(platform,space)
    assert len(seen)==1 and len(seen[0])==1 and len(task['incremental']['reused_services'])==1
    merged=WorkspaceStore(delta/'workspace.yaml').read_json_prefer_backend('java-symbol-index.json',[])
    assert any(r['file'].startswith('right/') and any(m=='unchanged' for m in r.get('methods',[])) for r in merged)
    # 删除清单强制冷构建，事实集合应与增量结果一致。
    (delta/'source-manifest.json').unlink()
    _,cold=build(platform,space)
    rebuilt=WorkspaceStore(cold/'workspace.yaml').read_json_prefer_backend('java-symbol-index.json',[])
    assert sorted(json.dumps(row,sort_keys=True) for row in merged)==sorted(json.dumps(row,sort_keys=True) for row in rebuilt)
    import sqlite3
    def edges(directory):
        with sqlite3.connect(directory/'graph/graph.db') as db:
            return db.execute('SELECT source_id,target_id,type FROM edges ORDER BY source_id,target_id,type').fetchall()
    assert edges(delta)==edges(cold)


def test_full_rebuild_counts_actual_source_edits():
    old = {'schema': 1, 'config': 'old', 'files': {'same': 1, 'edited': 1, 'gone': 1}}
    new = {'schema': 1, 'config': 'new', 'files': {'same': 1, 'edited': 2, 'new': 1}}
    plan = plan_incremental(old, new, ['a', 'b'])
    assert plan['mode'] == 'full'
    assert plan['changed_services'] == ['a', 'b']
    assert (plan['added_files'], plan['modified_files'], plan['deleted_files']) == (1, 1, 1)
