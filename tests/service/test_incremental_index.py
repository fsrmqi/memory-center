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
    assert delta['incremental']['graph_mode'] == 'narrow'
    assert calls[-1]['graph_path_only'] is True
    assert calls[-1]['resolve_all_relations'] is False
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
    """stat-cache 使用 (dev, ino, mtime_ns, ctime_ns, size)：命中且不在 racy 窗口时不读盘；
    racy 窗口内、等长保留 mtime 改写（ctime 变更）或 force_content=True 时重新哈希。"""
    import hashlib
    import os
    import time

    from memory_center.platform.jobs import _RACY_WINDOW_NS, _digest_with_stat_cache

    f = tmp_path / 'Sample.java'
    f.write_text('class before {}', encoding='utf-8')
    real_digest = hashlib.sha256(b'class before {}').hexdigest()
    old_ns = time.time_ns() - (_RACY_WINDOW_NS * 10)
    os.utime(f, ns=(old_ns, old_ns))
    st = f.stat()

    # 1. 非 racy 窗口 + 全 5 项元数据命中：直接复用缓存哈希，不再读盘。
    fake_cache = {str(f): (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size, 'cached-digest')}
    now_safe = max(st.st_mtime_ns, st.st_ctime_ns) + _RACY_WINDOW_NS * 10
    digests, updated = _digest_with_stat_cache([f], fake_cache, now_ns=now_safe)
    assert digests[str(f)] == 'cached-digest'
    assert updated[str(f)][5] == 'cached-digest'

    # 2. racy 窗口内（mtime 或 ctime 刚更新）：强制重新读盘计算真实哈希。
    digests_racy, updated_racy = _digest_with_stat_cache([f], fake_cache, now_ns=st.st_ctime_ns + 100)
    assert digests_racy[str(f)] == real_digest
    assert updated_racy[str(f)][5] == real_digest

    # 3. P0-2：等长改写 + 保留原 mtime_ns，内核更新 ctime_ns 后必然失效并重读。
    f.write_text('class afterX {}', encoding='utf-8')
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
    edited_digest = hashlib.sha256(b'class afterX {}').hexdigest()
    digests_edited, _ = _digest_with_stat_cache([f], fake_cache, now_ns=now_safe)
    assert digests_edited[str(f)] == edited_digest

    # 4. force_content=True 始终跳过缓存全量哈希。
    digests_forced, _ = _digest_with_stat_cache([f], fake_cache, now_ns=now_safe, force_content=True)
    assert digests_forced[str(f)] == edited_digest


def test_overlapping_parent_child_incremental_updates_both_services(service):
    """P0-1：父子服务重叠时修改同一 Java 文件，增量更新后父子两边符号必须同步更新。"""
    _, _, platform, spaces = service
    space = spaces[0]
    root = Path(space['root'])
    child_dir = root / 'parent' / 'child'
    child_dir.mkdir(parents=True)
    target = child_dir / 'Svc.java'
    target.write_text('package demo; public class Svc { public void before() {} }', encoding='utf-8')
    services = [
        {'service_id': 'parent', 'name': 'parent', 'path': 'parent', 'type': 'spring-boot-service', 'exclude_paths': []},
        {'service_id': 'child', 'name': 'child', 'path': 'parent/child', 'type': 'spring-boot-service', 'exclude_paths': []},
    ]
    space = platform.catalog.update(space['workspace_id'], space['revision'], services=services)
    settings(platform, space['workspace_id'], 'off')
    build(platform, space)

    target.write_text('package demo; public class Svc { public void afterX() {} }', encoding='utf-8')
    delta, gen_dir = build(platform, space)
    expected_ids = sorted(s['service_id'] for s in space['services'])
    assert sorted(delta['incremental']['changed_services']) == expected_ids
    symbols = WorkspaceStore(gen_dir / 'workspace.yaml').read_json_prefer_backend('java-symbol-index.json', [])
    by_project = {row['project']: row['methods'] for row in symbols}
    assert sorted(by_project) == expected_ids
    assert all(methods == ['afterX'] for methods in by_project.values())


def test_new_knowledge_document_invalidates_fast_path(service):
    """P0-3：源码未变但新增受管知识文档后，不得误走快速复用，新文档必须可被检索。"""
    _, _, platform, spaces = service
    space = spaces[0]
    wid = space['workspace_id']
    settings(platform, wid, 'off')
    build(platform, space)

    platform.store.create('document', {
        'workspace_id': wid, 'owner': 'admin', 'title': 'UniqueDocTitle',
        'content': 'specialuniqueknowledgeword42', 'status': 'active',
    })
    rebuilt, _ = build(platform, space)
    assert not (rebuilt.get('incremental') or {}).get('fast_path')
    res = platform.retrieval.search(space, platform.administrator(), 'specialuniqueknowledgeword42', 'keyword', 5)
    assert res['state'] == 'FOUND' and len(res['items']) >= 1


def test_missing_graph_db_bypasses_fast_path_and_rebuilds(service):
    """P0-4：底层 graph.db 丢失时快速通道必须拦截并自动回退重建，不得误报成功。"""
    _, _, platform, spaces = service
    space = spaces[0]
    settings(platform, space['workspace_id'], 'off')
    _, first_dir = build(platform, space)
    (first_dir / 'graph' / 'graph.db').unlink()

    repaired, second_dir = build(platform, space)
    assert not (repaired.get('incremental') or {}).get('fast_path')
    assert (second_dir / 'graph' / 'graph.db').is_file()


def test_finish_running_job_never_overwrites_cancelled(service):
    """P1-5：任务已 cancelled 后，条件结束函数不得将其覆盖为 succeeded。"""
    _, _, platform, spaces = service
    job = platform.store.create('job', {'workspace_id': spaces[0]['workspace_id'], 'status': 'running', 'progress': 50})
    platform.jobs.cancel(job['id'])
    ok, current = platform.store.finish_running_job(job['id'], {'phase': 'publishing', 'detail': 'fast'})
    assert ok is False
    assert current['status'] == 'cancelled'
    assert platform.store.get('job', job['id'])['status'] == 'cancelled'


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


def test_narrow_incremental_updates_changed_and_reverse_callers_matching_cold(service):
    """验证反向依赖真增量（graph_mode=narrow）：仅重建变更文件与反向调用方，结果与冷构建一致。"""
    import sqlite3

    from memory_center.platform.incremental_index import compute_narrow_graph_paths

    _, _, platform, spaces = service
    space = spaces[0]
    root = Path(space['root'])
    for name in ('api', 'caller', 'other'):
        (root / name).mkdir()
    (root / 'api' / 'Target.java').write_text(
        'package api; public class Target { public void oldOp() {} }\n', encoding='utf-8'
    )
    (root / 'caller' / 'Client.java').write_text(
        'package caller; import api.Target; public class Client { private Target target; public void run() { target.oldOp(); } }\n',
        encoding='utf-8',
    )
    (root / 'other' / 'Unrelated.java').write_text(
        'package other; public class Unrelated { public void idle() {} }\n', encoding='utf-8'
    )
    services = [{'service_id': n, 'name': n, 'path': n, 'type': 'java', 'exclude_paths': []} for n in ('api', 'caller', 'other')]
    space = platform.catalog.update(space['workspace_id'], space['revision'], services=services)
    settings(platform, space['workspace_id'], 'off')
    _, base_dir = build(platform, space)

    # 配置文件变更必须回退全量关系重算。
    assert compute_narrow_graph_paths(base_dir / 'graph' / 'graph.db', ['api/application.yml']) is None
    narrow = compute_narrow_graph_paths(base_dir / 'graph' / 'graph.db', ['api/Target.java'])
    assert narrow is not None
    assert 'api/Target.java' in narrow
    assert 'caller/Client.java' in narrow
    assert 'other/Unrelated.java' not in narrow

    # 修改 api/Target.java 方法名并触发真增量。
    (root / 'api' / 'Target.java').write_text(
        'package api; public class Target { public void newOp() {} }\n', encoding='utf-8'
    )
    task, delta_dir = build(platform, space)
    assert task['incremental']['mode'] == 'incremental'
    assert task['incremental']['graph_mode'] == 'narrow'
    assert task['incremental']['narrow_affected_files'] >= 2

    # 对比冷全量图边集与符号，必须完全一致。
    (delta_dir / 'source-manifest.json').unlink()
    _, cold_dir = build(platform, space)

    def edges(directory):
        with sqlite3.connect(directory / 'graph' / 'graph.db') as db:
            return db.execute('SELECT source_id, target_id, type FROM edges ORDER BY source_id, target_id, type').fetchall()

    assert edges(delta_dir) == edges(cold_dir)
    # 确认旧方法节点已被清除，新方法节点存在。
    with sqlite3.connect(delta_dir / 'graph' / 'graph.db') as db:
        names = {r[0] for r in db.execute("SELECT name FROM nodes WHERE file_path='api/Target.java'").fetchall()}
    assert 'newOp' in names or any('newOp' in n for n in names)
    assert not any('oldOp' in n for n in names)
