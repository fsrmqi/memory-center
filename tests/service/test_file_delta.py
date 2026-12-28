"""File deltas must keep public generations, unchanged chunks, and caller evidence consistent."""
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from memory_center.core.foundation.catalog import CatalogError
from memory_center.platform.code_graph import publish_code_graph
from memory_center.platform.incremental_index import _verified_graph, record_verified_graph
from tests.service import test_platform
from tests.service.test_compact_delta import snapshot
from tests.service.test_incremental_index import build
from tests.service.test_project_embedding import settings

service = test_platform.service


def test_other_language_duplicate_does_not_force_java_rebuild(tmp_path):
    first, second, third = [tmp_path / f for f in ('First.java', 'Other.java', 'overload.js')]
    first.write_text('package demo; class First { void f(){ Other.target(); } }')
    second.write_text('package demo; class Other { static void target() {} }')
    third.write_text('function dup(){} function dup(){}')
    files = [first, second, third]

    def index(name, baseline=None, path=first):
        out = tmp_path / name
        out.mkdir()
        hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
        return publish_code_graph(out, tmp_path, files, None, None, None, hashes, None, None, baseline, [path.name])

    index('base')
    db = tmp_path / 'base/code-graph.db'
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT sum(declarations)-(SELECT count(*) FROM cg_symbols) FROM cg_units").fetchone()[0] > 0
    first.write_text('package demo; class First { void f(){ Other.target(); Other.target(); } }')
    summary, mode, count = index('edited', db)
    assert (mode, count) == ('files', 1)
    assert summary == index('cold')[0]
    assert snapshot(tmp_path / 'edited') == snapshot(tmp_path / 'cold')
    assert len(snapshot(tmp_path / 'edited')['cg_edges']) == 2
    third.write_text(third.read_text() + ' ')
    assert index('unsafe', tmp_path / 'edited/code-graph.db', third)[1] == 'full'


def test_metadata_delta_preserves_unedited_rows_and_latest_search(service, monkeypatch):
    _, _, platform, spaces = service
    space = spaces[0]
    wid = space['workspace_id']
    settings(platform, wid, 'off')
    path = Path(space['root']) / 'Entry.java'
    first, original = build(platform, space)

    def other_rows():
        with platform.store.db.connection() as db:
            return [tuple(row) for row in db.execute(
                "SELECT rowid,* FROM chunks WHERE workspace_id=? AND source_id!='code:Entry.java' ORDER BY id", (wid,))]

    if not platform.store.db.url:
        old_rows = other_rows()
        assert old_rows
    text = path.read_text()
    path.write_text(text + ' // newlyindexedmarker')
    job, current = build(platform, space)
    if platform.store.db.url:
        assert not job['incremental']['chunk_delta']
        return
    assert job['incremental']['metadata_only'] and job['incremental']['chunk_files'] == 1
    assert job['incremental']['chunk_delta'] and other_rows() == old_rows
    assert current != original
    with closing(sqlite3.connect(current / 'graph/graph.db')) as db:
        metadata = db.execute(
            "SELECT metadata_json FROM nodes WHERE type='File' AND file_path IN ('Entry.java', './Entry.java')"
        ).fetchone()
        assert json.loads(metadata[0])['source_size'] == path.stat().st_size

    def search(term):
        return platform.retrieval.search(space, platform.administrator(), term, 'keyword', 5)

    found = search('newlyindexedmarker')
    assert found['generation'] == job['id'] == found['items'][0]['generation']
    assert build(platform, space)[0]['incremental']['fast_path']
    platform.knowledge.document(wid, 'fresh.txt', 'updatedknowledgeitem')
    assert build(platform, space)[0]['incremental']['knowledge_only']
    assert search('updatedknowledgeitem')['state'] == 'FOUND'
    path.write_text(text)
    restored, _ = build(platform, space)
    assert restored['incremental']['chunk_delta']
    assert not search('newlyindexedmarker')['items']
    assert search('updatedknowledgeitem')['state'] == 'FOUND'
    assert build(platform, space)[0]['incremental']['fast_path']
    added = path.with_name('Another.java')
    added.write_text('class Another {} // topologymarker')
    job, _ = build(platform, space)
    assert job['incremental']['chunk_delta'] and job['incremental']['chunk_files'] == 1
    assert search('topologymarker')['items'][0]['source']['path'] == 'Another.java'
    moved = added.rename(path.with_name('Moved.java'))
    job, _ = build(platform, space)
    assert job['incremental']['moved_candidates'] == 1 and job['incremental']['replaced_sources'] == 2
    assert [h['source']['path'] for h in search('topologymarker')['items']] == ['Moved.java']
    moved.unlink()
    job, _ = build(platform, space)
    assert job['incremental']['chunk_delta'] and job['incremental']['chunk_files'] == 0
    assert job['measurements']['target_ms'] == 5000
    assert not search('topologymarker')['items']
    assert build(platform, space)[0]['measurements']['target_ms'] == 2000
    assert search('updatedknowledgeitem')['state'] == 'FOUND'


def test_cancelled_delta_does_not_remove_chunks(service):
    _, _, platform, spaces = service
    if platform.store.db.url:
        pytest.skip('SQLite publication')
    space = spaces[0]
    wid = space['workspace_id']
    settings(platform, wid, 'off')
    _, generation = build(platform, space)
    baseline = platform.store.get('index', wid)
    job = platform.store.create('job', {'workspace_id': wid, 'status': 'cancelled'})
    with pytest.raises(CatalogError, match='取消'):
        platform.store.publish_code_changes(baseline, job['id'], [], str(generation / 'workspace.yaml'), ['Entry.java'])
    assert baseline == platform.store.get('index', wid)
    assert build(platform, space)[0]['incremental']['fast_path']


def test_validation_receipt_does_not_survive_graph_replacement(tmp_path):
    (tmp_path / 'graph').mkdir()
    graph = tmp_path / 'graph/graph.db'
    with closing(sqlite3.connect(graph)) as db:
        db.execute('CREATE TABLE demo(a)')
    record_verified_graph(tmp_path)
    assert _verified_graph(tmp_path, graph)
    other = graph.with_suffix('.new')
    other.write_bytes(graph.read_bytes())
    other.replace(graph)
    assert not _verified_graph(tmp_path, graph)


def test_scan_with_stats_skips_symlinks_and_detects_racy_edits(tmp_path):
    """验证 os.scandir 扫描跳过符号链接且复用 stat 后仍严格检测 racy 窗口内等长修改。"""
    import os

    from memory_center.platform.jobs import IndexLimits, _digest_with_stat_cache, scan_source_files_with_stats

    target_dir = tmp_path / 'src'
    target_dir.mkdir()
    outside = tmp_path / 'outside.java'
    outside.write_text('class Outside {}', encoding='utf-8')
    good = target_dir / 'Demo.java'
    good.write_text('class Demo { void before() {} }', encoding='utf-8')
    link_file = target_dir / 'Link.java'
    link_dir = target_dir / 'link_sub'
    os.symlink(outside, link_file)
    os.symlink(target_dir, link_dir)

    limits = IndexLimits(max_files=100, max_total_bytes=10_000_000, max_file_bytes=1_000_000,
                         allow_large=True, memory_limit_bytes=0, timeout_seconds=0)
    files, stats = scan_source_files_with_stats(target_dir, limits)
    assert [p.name for p in files] == ['Demo.java']
    assert str(good) in stats

    # 非 racy 窗口命中缓存；等长修改保留 mtime 但 ctime 变更仍必须重新计算哈希。
    st = stats[str(good)]
    future_ns = max(st.st_mtime_ns, st.st_ctime_ns) + 10_000_000_000
    d1, cache = _digest_with_stat_cache(files, {}, now_ns=future_ns, prefetched_stats=stats)
    good.write_text('class Demo { void afterX() {} }', encoding='utf-8')
    os.utime(good, ns=(st.st_atime_ns, st.st_mtime_ns))
    files2, stats2 = scan_source_files_with_stats(target_dir, limits)
    d2, _ = _digest_with_stat_cache(files2, cache, now_ns=future_ns + 10_000_000_000, prefetched_stats=stats2)
    assert d2[str(good)] != d1[str(good)]


def test_source_change_during_delta_aborts_without_corrupting_baseline(service, monkeypatch):
    """验证增量发布前源码再次变化时会拒绝发布，保留上一代索引与分块完整一致。"""
    import memory_center.platform.jobs as jobs_mod

    _, _, platform, spaces = service
    if platform.store.db.url:
        pytest.skip('SQLite delta path')
    space = spaces[0]
    wid = space['workspace_id']
    settings(platform, wid, 'off')
    build(platform, space)
    before_index = platform.store.get('index', wid)
    path = Path(space['root']) / 'Entry.java'
    path.write_text(path.read_text() + ' // firstchange')

    real_scan = jobs_mod.scan_source_files_with_stats
    calls = {'n': 0}

    def mutate_before_recheck(*args, **kwargs):
        calls['n'] += 1
        if calls['n'] >= 2:
            path.write_text(path.read_text() + ' // concurrentedit')
        return real_scan(*args, **kwargs)

    monkeypatch.setattr(jobs_mod, 'scan_source_files_with_stats', mutate_before_recheck)
    job = platform.store.create('job', {'workspace_id': wid, 'status': 'running',
                                        'config_version': space['config_version']})
    jobs_mod.run_index(platform.store.db.data_dir, platform.store.db.url, space, job['id'], file_workers=0)
    failed = platform.store.get('job', job['id'])
    assert failed['status'] == 'failed'
    assert failed.get('error_code') == 'SOURCE_CHANGED' or 'SOURCE_CHANGED' in str(failed)
    assert platform.store.get('index', wid) == before_index
    found = platform.retrieval.search(space, platform.administrator(), 'concurrentedit', 'keyword', 5)
    assert not found['items']


def test_concurrent_cancel_during_code_delta_publish_preserves_chunks_and_fts(service):
    """验证并发取消与 publish_code_changes 交错时，分块与 FTS5 均不被修改。"""
    import threading

    _, _, platform, spaces = service
    if platform.store.db.url:
        pytest.skip('SQLite publication')
    space = spaces[0]
    wid = space['workspace_id']
    settings(platform, wid, 'off')
    _, generation = build(platform, space)
    baseline = platform.store.get('index', wid)
    storage = baseline.get('chunk_generation', baseline['generation'])

    def db_counts():
        with platform.store.db.connection() as conn:
            c = conn.execute('SELECT COUNT(*) FROM chunks WHERE workspace_id=? AND generation=?', (wid, storage)).fetchone()[0]
            f = conn.execute('SELECT COUNT(*) FROM chunk_fts WHERE workspace_id=?', (wid,)).fetchone()[0]
            return c, f

    before_counts = db_counts()
    job = platform.store.create('job', {'workspace_id': wid, 'status': 'running',
                                        'config_version': space['config_version'],
                                        'embedding_mode': 'off',
                                        'embedding_settings_revision': baseline['embedding_settings_revision'],
                                        'wiki_signature': baseline['wiki_signature'],
                                        'knowledge_signature': baseline['knowledge_signature'],
                                        'code_coverage': baseline['code_coverage']})
    errors = []

    def try_cancel():
        platform.store.update('job', job['id'], {'status': 'cancelled'})

    def try_publish():
        try:
            platform.store.publish_code_changes(baseline, job['id'], [], str(generation / 'workspace.yaml'), ['Entry.java'])
        except CatalogError as exc:
            errors.append(exc.code)

    t1 = threading.Thread(target=try_cancel)
    t2 = threading.Thread(target=try_publish)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    final_job = platform.store.get('job', job['id'])
    assert final_job['status'] in ('cancelled', 'succeeded')
    if final_job['status'] == 'cancelled':
        assert errors == ['JOB_CANCELLED']
        assert platform.store.get('index', wid) == baseline
        assert db_counts() == before_counts


def test_seed_facts_rejects_pending_wal_even_with_verified_receipt(tmp_path, monkeypatch):
    """存在未 checkpoint 的 graph.db-wal 时，即使主文件指纹与凭据一致也必须走 backup 并保留 WAL 数据。"""
    from contextlib import closing

    from memory_center.platform import incremental_index as ii

    prev = tmp_path / 'prev'
    nxt = tmp_path / 'next'
    (prev / 'graph').mkdir(parents=True)
    (prev / 'index').mkdir(parents=True)
    db_path = prev / 'graph' / 'graph.db'
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('CREATE TABLE t(x INTEGER)')
        conn.execute('INSERT INTO t VALUES (1)')
        conn.commit()
    ii.record_verified_graph(prev)
    assert (prev / 'verified-graph.json').is_file()

    wal_conn = sqlite3.connect(db_path, isolation_level=None)
    try:
        wal_conn.execute('PRAGMA wal_autocheckpoint=0')
        wal_conn.execute('INSERT INTO t VALUES (2)')
        wal = db_path.with_name('graph.db-wal')
        assert wal.exists() and wal.stat().st_size > 0
        monkeypatch.setattr(ii, '_clone_snapshot', lambda src, dst: pytest.fail('must not clone when WAL is pending'))
        mode = ii.seed_facts(prev, nxt)
        assert mode == 'backup'
        with closing(sqlite3.connect(nxt / 'graph' / 'graph.db')) as dst:
            assert dst.execute('SELECT x FROM t ORDER BY x').fetchall() == [(1,), (2,)]
    finally:
        wal_conn.close()


def test_refresh_file_metadata_missing_file_raises_source_changed(service):
    """文件在元数据刷新阶段消失时应抛 SOURCE_CHANGED，而非未包装的 FileNotFoundError。"""
    from memory_center.platform.incremental_index import refresh_file_metadata

    _, _, platform, spaces = service
    space = spaces[0]
    wid = space['workspace_id']
    settings(platform, wid, 'off')
    _, generation = build(platform, space)
    manifest = json.loads((generation / 'source-manifest.json').read_text())
    missing = Path(space['root']) / 'Entry.java'
    missing.unlink()
    with pytest.raises(CatalogError) as exc_info:
        refresh_file_metadata(generation / 'workspace.yaml', ['Entry.java'], manifest)
    assert exc_info.value.code == 'SOURCE_CHANGED'


def test_source_files_with_stats_skips_fifo(tmp_path):
    """命名管道即使带有源码扩展名也必须被跳过，避免后续读取阻塞。"""
    import os

    from memory_center.platform.jobs import source_files_with_stats

    if not hasattr(os, 'mkfifo'):
        pytest.skip('os.mkfifo unavailable')
    (tmp_path / 'Real.java').write_text('class Real {}')
    os.mkfifo(tmp_path / 'Pipe.java')
    found = [path.name for path, _st in source_files_with_stats(tmp_path)]
    assert found == ['Real.java']


@pytest.mark.parametrize('modified', [False, True], ids=['unchanged', 'delta'])
def test_save_during_final_scan_rejects_publication(service, monkeypatch, modified):
    from memory_center.platform import jobs

    _, _, platform, spaces = service
    space = spaces[0]
    wid = space['workspace_id']
    settings(platform, wid, 'off')
    _, original = build(platform, space)
    path = Path(space['root']) / 'Entry.java'
    if modified:
        path.write_text(path.read_text() + ' // first save')

    # Exercise a cache hit deterministically without waiting for the racy window.
    monkeypatch.setattr(jobs, '_RACY_WINDOW_NS', 0)
    scan = jobs.source_files_with_stats
    saves = []

    def save_after_stat(*args, **kwargs):
        for pair in scan(*args, **kwargs):
            yield pair
            if pair[0] == path:
                saves.append(path)
                if len(saves) == 2:
                    path.write_text(path.read_text() + ' // concurrent save')

    monkeypatch.setattr(jobs, 'source_files_with_stats', save_after_stat)
    job = platform.store.create('job', {'workspace_id': wid, 'status': 'running',
                                        'config_version': space['config_version']})
    jobs.run_index(platform.store.db.data_dir, platform.store.db.url, space, job['id'])
    failed = platform.store.get('job', job['id'])
    assert len(saves) == 2
    assert failed['status'] == 'failed' and failed['error'] == 'SOURCE_CHANGED'
    assert Path(platform.store.get('index', wid)['workspace_file']).parent == original


def test_failed_directory_scan_does_not_publish_deletions(tmp_path, monkeypatch):
    import os
    from memory_center.platform.jobs import source_files_with_stats
    child = tmp_path / 'unavailable'
    child.mkdir()
    (child / 'Valid.java').write_text('class Valid {}')
    scan = os.scandir

    def read(path):
        if path == str(child):
            raise PermissionError('test')
        return scan(path)

    monkeypatch.setattr(os, 'scandir', read)
    with pytest.raises(CatalogError, match='完整扫描'):
        list(source_files_with_stats(tmp_path))
