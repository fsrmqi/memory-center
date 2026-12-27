"""Cross-stage regression tests for the indexing pipeline."""
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from memory_center.core.foundation.models import ServiceConfig, WorkspaceConfig
from memory_center.core.storage.graph import GraphEdge, GraphNode
from memory_center.core.storage.runtime import RuntimeStore
from memory_center.platform.code_graph import write_code_graph_sqlite
from memory_center.platform.incremental_index import reference_seeds, seed_facts
from memory_center.platform.jobs import assign_all_services, assign_services
from memory_center.platform.source_events import SourceEvents
from scripts.bench_edge_dictionary import measure
from tests.service import test_platform
from tests.service.test_incremental_index import build
from tests.service.test_project_embedding import settings

service = test_platform.service


def test_cache_all_directory_owners(tmp_path):
    services = [ServiceConfig(name=n, path=p, type='java')
                for n, p in [('parent', 'src'), ('child', 'src/lib'), ('same', './src/lib')]]
    config = WorkspaceConfig('test', str(tmp_path), services)
    files = [tmp_path / p for p in ('src/A', 'src/lib/B', 'src/lib/C', 'src2/D', 'src/lib')]
    for single, assign in [(True, assign_services), (False, assign_all_services)]:
        expected = {s.name: [] for s in services}
        for f in files:
            for s in sorted(services, key=lambda v: -len(config.resolve_service_path(v).parts)):
                if f.is_relative_to(config.resolve_service_path(s)):
                    expected[s.name].append(str(f))
                    if single:
                        break
        assert assign(config, files) == expected


def test_graph_batches_keep_last_and_roll_back(tmp_path):
    with RuntimeStore(tmp_path / 'graph.db') as graph:
        with graph.rebuild_stream(batch_size=1) as (nodes, edges):
            nodes.extend([GraphNode('n', 'Class', 'before'), GraphNode('n', 'Class', 'after')])
            edges.extend([GraphEdge('e', 'n', 'n', 'REF', value) for value in (0.2, 0.7)])
        with pytest.raises(RuntimeError):
            with graph.rebuild_stream(batch_size=1) as (nodes, _):
                nodes.append(GraphNode('new', 'Class', 'new'))
                raise RuntimeError('cancelled')
        conn = graph.connect()
        assert conn.execute('select name from nodes').fetchone()[0] == 'after'
        assert conn.execute('select confidence from edges').fetchone()[0] == 0.7


def test_retained_relation_not_rewritten(tmp_path):
    with RuntimeStore(tmp_path / 'graph.db') as graph:
        nodes = [GraphNode(k, 'Method', k, file_path='x') for k in 'abc']
        edges = [GraphEdge(k, 'a', k, 'REF') for k in 'bc']
        graph.bulk_write(nodes, edges)
        conn = graph.connect()
        for action in ('DELETE', 'UPDATE'):
            conn.execute(f"""CREATE TEMP TRIGGER guard_{action} BEFORE {action} ON edges
                WHEN OLD.id='b' BEGIN SELECT RAISE(ABORT,'rewritten'); END""")
        graph.partial_rebuild(nodes, edges[:1], set(), ['x'])
        assert [r[0] for r in conn.execute('select id from edges')] == ['b']


def test_snapshot_wal_and_dictionary_roundtrip(tmp_path):
    src = tmp_path / 'original'
    dst = tmp_path / 'snapshot'
    path = src / 'graph/graph.db'
    with RuntimeStore(path) as graph:
        graph.bulk_write([], [GraphEdge(key, 'a', 'b', 'REF') for key in ('', 'opaque-id', 'REF:a->b')])
        seed_facts(src, dst)
        copy = dst / 'graph/graph.db'
        assert not copy.samefile(path)
        assert measure(copy)['edges'] == 3
        with closing(sqlite3.connect(copy)) as db:
            db.execute('delete from edges')
            db.commit()
        assert graph.connect().execute('select count(*) from edges').fetchone()[0] == 3


def test_pending_dependency_after_new_method(tmp_path):
    old, new = (tmp_path / name for name in ('old', 'new'))
    for db in (old, new):
        with closing(sqlite3.connect(db)) as c:
            c.executescript("""CREATE TABLE cg_symbols(id,name,path);
                CREATE TABLE cg_edges(path,target);
                CREATE TABLE cg_pending(name,path);""")
            if db == old:
                c.execute("INSERT INTO cg_pending VALUES('missing','Caller.java')")
            else:
                c.execute("INSERT INTO cg_symbols VALUES(1,'missing','Impl.java')")
            c.commit()
    assert reference_seeds(old, new, ['Impl.java']) == ['Caller.java', 'Impl.java']
    assert reference_seeds(old, new, ['Impl.java'], budget=1) is None


def test_event_hint_or_timer_fallback(tmp_path):
    watcher = SourceEvents()
    try:
        watcher.add(tmp_path)
        enabled = watcher.fd >= 0
        assert not watcher.changed()
        (tmp_path / 'a.java').write_text('class A {}')
        assert watcher.changed() == enabled
    finally:
        watcher.close()
    assert not watcher.changed()


def test_knowledge_only_never_rebuilds_code(service, monkeypatch):
    _, _, platform, spaces = service
    space = spaces[0]
    wid = space['workspace_id']
    settings(platform, wid, 'off')
    _, first = build(platform, space)
    for target in ('code_graph.build_code_graph', 'incremental_index.seed_facts'):
        monkeypatch.setattr('memory_center.platform.' + target, lambda *a, **kw: pytest.fail('code rebuild'))
    platform.knowledge.document(wid, 'note.txt', 'knowledgeonlysentinel')
    task, second = build(platform, space)
    assert first == second and task['incremental']['knowledge_only']
    assert platform.retrieval.search(space, platform.administrator(), 'knowledgeonlysentinel', 'keyword', 3)['items']
    assert build(platform, space)[0]['incremental']['fast_path']


def test_java_whitespace_stops_propagation(service):
    _, _, platform, spaces = service
    space = spaces[0]
    settings(platform, space['workspace_id'], 'off')
    f = Path(space['root']) / 'Entry.java'
    f.write_text('package demo; public class Entry { public void hello() {} }')
    build(platform, space)
    f.write_text(f.read_text() + ' ')
    task, _ = build(platform, space)
    assert task['incremental']['facts_unchanged']
    assert task['incremental']['narrow_affected_files'] == 1
    assert task['measurements']['phase_ms']['code_graph'] >= 0


def test_pending_paths_are_deduplicated_and_indexed(tmp_path):
    unresolved = [dict(path=path, caller='x', callee='api.save', line=i, reason='missing')
                  for i, path in enumerate(('a', 'a', 'b'), 1)]
    path = write_code_graph_sqlite(tmp_path, dict(symbols=[], edges=[], coverage={}, unresolved=unresolved))
    with closing(sqlite3.connect(path)) as db:
        query = "SELECT path FROM cg_pending WHERE name='save'"
        assert sorted(db.execute(query)) == [('a',), ('b',)]
        assert db.execute("SELECT count(*) FROM cg_unresolved").fetchone()[0] == 3
        assert any('PRIMARY KEY' in row[-1] and 'name' in row[-1]
                   for row in db.execute('EXPLAIN QUERY PLAN ' + query))


def test_unsupported_reflink_uses_independent_backup(tmp_path, monkeypatch):
    fcntl = pytest.importorskip('fcntl')
    source = tmp_path / 'source'
    target = tmp_path / 'target'
    path = Path('graph/graph.db')
    (source / path).parent.mkdir(parents=True)
    with closing(sqlite3.connect(source / path)) as db:
        db.execute('CREATE TABLE facts AS SELECT 17 AS value')
        db.commit()

    calls = []

    def unsupported(dest, request, src):
        calls.append(request)
        raise OSError('reflink not supported')

    monkeypatch.setattr(fcntl, 'ioctl', unsupported)
    assert seed_facts(source, target) == 'backup'
    assert calls == [0x40049409]
    assert not (target / path).samefile(source / path)
    with closing(sqlite3.connect(target / path)) as db:
        assert db.execute('SELECT value FROM facts').fetchone() == (17,)


def test_failed_last_batch_restores_graph_and_indexes(tmp_path):
    with RuntimeStore(tmp_path / 'graph.db') as graph:
        graph.bulk_write([GraphNode('old', 'Class', 'old')], [GraphEdge('old', 'old', 'old', 'REF')])
        db = graph.connect()
        indexes = "SELECT name FROM sqlite_master WHERE type='index' ORDER BY name"
        before = db.execute(indexes).fetchall()
        db.execute("""CREATE TEMP TRIGGER fail_last BEFORE INSERT ON edges
                      WHEN NEW.id='last' BEGIN SELECT RAISE(ABORT,'last batch'); END""")
        with pytest.raises(sqlite3.IntegrityError, match='last batch'):
            with graph.rebuild_stream(batch_size=1) as (nodes, edges):
                nodes.append(GraphNode('new', 'Class', 'new'))
                for key in ('first', 'last'):
                    edges.append(GraphEdge(key, 'new', 'new', 'REF'))
        assert db.execute(indexes).fetchall() == before
        for table in ('nodes', 'edges'):
            assert [row[0] for row in db.execute(f'SELECT id FROM {table}')] == ['old']
