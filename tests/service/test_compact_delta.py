"""The compact indexes must preserve complete graph answers, including evidence."""
import hashlib
import json
import sqlite3
from contextlib import closing

import pytest

from memory_center.core.storage.graph import GraphEdge, GraphNode
from memory_center.core.storage.runtime import RuntimeStore
from memory_center.platform.code_graph import publish_code_graph
from tests.service import test_platform
from tests.service.test_incremental_index import build
from tests.service.test_project_embedding import settings

service = test_platform.service


def snapshot(directory):
    with closing(sqlite3.connect(directory / 'code-graph.db')) as db:
        return {table: sorted(db.execute('SELECT * FROM ' + table)) for table in
                ('cg_symbols', 'cg_edges', 'cg_unresolved', 'cg_pending', 'cg_units')}


@pytest.mark.parametrize('language,source,other', [
    ('java', 'class A { void a() { this.b(); } void b() {} }', 'class B { void b(){} }'),
    ('py', 'from other import b\ndef a(): b()\n', 'def b(): pass\n'),
    ('ts', "import {b} from './other'; function a(){ b(); }", 'export function b(){}'),
])
def test_file_delta_matches_full(tmp_path, language, source, other):
    first, second = [tmp_path / f'{name}.{language}' for name in ('first', 'other')]
    first.write_text(source)
    second.write_text(other)

    def index(name, previous=None):
        out = tmp_path / name
        out.mkdir()
        files = [first, second]
        hashes = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
        return publish_code_graph(out, tmp_path, files, None, None, None, hashes, None, None,
                                  previous, [first.name])

    index('old')
    baseline = tmp_path / 'old' / 'code-graph.db'
    before = snapshot(baseline.parent)
    first.write_text(source.replace('b()', 'missing()', 1))
    summary, mode, count = index('updated', baseline)
    assert (mode, count) == ('files', 1)
    assert summary == index('cold')[0]
    assert snapshot(tmp_path / 'updated') == snapshot(tmp_path / 'cold')
    assert before == snapshot(baseline.parent)
    first.write_text(source)
    assert index('restored', tmp_path / 'updated' / 'code-graph.db')[1] == 'files'
    assert before == snapshot(tmp_path / 'restored')
    first.write_text(source.replace('a()', 'renamed()'))
    assert index('renamed', baseline)[1] == 'full'


def test_compact_edges_reopen_replace_rollback(tmp_path):
    db_path = tmp_path / 'graph.db'
    with RuntimeStore(db_path) as graph:
        graph.bulk_write([], [GraphEdge('old', 'a', 'b', 'REF')])
        with graph.rebuild_stream(compact=True, batch_size=1) as (nodes, edges):
            nodes.extend(GraphNode(k, 'Class', k, file_path=k) for k in 'abc')
            edges.extend(GraphEdge(key, 'a', 'b', 'REF') for key in ('REF:a->b', '', 'custom'))
            edges.append(GraphEdge('custom', 'b', 'c', 'REF', 0.3, {'why': 'test'}))
    with RuntimeStore(db_path) as graph:
        db = graph.connect()
        assert db.execute('SELECT count(*) FROM edges').fetchone()[0] == 3
        row = db.execute("SELECT * FROM edges WHERE id='custom'").fetchone()
        assert row['source_id'] == 'b' and row['confidence'] == 0.3 and json.loads(row['metadata_json'])['why'] == 'test'
        for col, idx in [('source_id', 'edge_forward'), ('target_id', 'edge_reverse')]:
            assert any(idx in r[-1] for r in db.execute(f"EXPLAIN QUERY PLAN SELECT * FROM edges WHERE {col}='b'"))
        graph.bulk_write([], [GraphEdge('custom', 'c', 'a', 'REF')])
        graph.replace_file_subgraph('a', [], [GraphEdge('next', 'a', 'c', 'REF')])
        assert sorted(row[0] for row in db.execute('SELECT id FROM edges')) == ['custom', 'next']
        db.execute("""CREATE TEMP TRIGGER fail BEFORE INSERT ON edge_rows
                      BEGIN SELECT RAISE(ABORT,'reject'); END""")
        with pytest.raises(sqlite3.IntegrityError, match='reject'):
            graph.rebuild([], [GraphEdge('no', 'a', 'b', 'REF')])
        assert sorted(row[0] for row in db.execute('SELECT id FROM edges')) == ['custom', 'next']


def test_published_storage(service):
    _, _, platform, spaces = service
    space = spaces[0]
    settings(platform, space['workspace_id'], 'off')
    _, directory = build(platform, space)
    with closing(sqlite3.connect(directory / 'graph/graph.db')) as db:
        assert db.execute("SELECT type FROM sqlite_master WHERE name='edges'").fetchone() == ('view',)
    assert build(platform, space)[0]['incremental']['fast_path']


def test_compact_bidirectional_traversal(tmp_path):
    from memory_center.core.storage.compact_edges import incident_edges

    with RuntimeStore(tmp_path / 'graph.db') as graph:
        with graph.rebuild_stream(compact=True) as (nodes, edges):
            nodes.extend(GraphNode(k, 'Class', k, file_path=k) for k in 'abc')
            edges.extend(GraphEdge(k, k[0], k[1], 'REF') for k in ('aa', 'ab', 'ca'))
        assert {e['id'] for e in graph.edges_for_node('a')} == {'aa', 'ab', 'ca'}
        assert len(graph.edges_for_node('a', limit=2)) == 2
        assert {e['id'] for e in graph.edges_for_node('a', 'upstream')} == {'aa', 'ca'}
        assert {e['id'] for e in graph.edges_for_node('a', 'downstream')} == {'aa', 'ab'}
        assert len(graph.traverse_edges('a', max_depth=1, edge_types=['REF'])) == 3
        assert not graph.traverse_edges('a', max_depth=1, edge_types=['OTHER'])
        assert set(graph.file_neighbors('a')) == {'b', 'c'}
        rows = graph.traverse_edges_batch(['a', 'b'])
        assert len(rows['a']) == 3 and len(rows['b']) == 1
        sql, args = incident_edges(['a', 'b'])
        plan = [r[-1] for r in graph.connect().execute(f'EXPLAIN QUERY PLAN SELECT * FROM {sql}', args)]
        assert any('edge_reverse' in item for item in plan)
        assert any('edge_forward' in item for item in plan)


def test_partial_file_keeps_claim_boundary(tmp_path):
    bad = tmp_path / 'bad.py'
    good = tmp_path / 'good.py'
    bad.write_text('def broken():\n  pass\nif :\n')
    good.write_text('from bad import broken\ndef ok(): broken()\n')

    def index(label, previous=None):
        directory = tmp_path / label
        directory.mkdir()
        hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (good, bad)}
        return publish_code_graph(directory, tmp_path, [good, bad], None, None, None, hashes, None, None,
                                  previous, [good.name])

    assert not index('base')[0]['complete']
    good.write_text('from bad import broken\ndef ok(): broken(); broken()\n')
    summary, mode, count = index('delta', tmp_path / 'base/code-graph.db')
    assert (mode, count) == ('files', 1)
    assert summary == index('cold')[0]
    assert snapshot(tmp_path / 'delta') == snapshot(tmp_path / 'cold')
    assert not summary['complete'] and summary['resolved_calls'] == 0


def test_java_handoff_without_persistent_cache(service, monkeypatch):
    from pathlib import Path

    _, _, platform, spaces = service
    space = spaces[0]
    settings(platform, space['workspace_id'], 'off')
    monkeypatch.setenv('MEMORY_CENTER_PARSE_CACHE_MB', '0')
    (Path(space['root']) / 'Handoff.java').write_text('class Handoff { void call() {} }')
    job, _ = build(platform, space)
    assert job['service_metrics']['java_in_process_hits'] >= 1
    assert 'parse_cache' not in job


def test_job_publishes_delta_and_recovers_lost_context(service):
    from pathlib import Path

    from tests.service.test_index_equivalence import graph_snapshot

    _, _, platform, spaces = service
    space = spaces[0]
    settings(platform, space['workspace_id'], 'off')
    root = Path(space['root'])
    source = root / 'Entry.java'
    (root / 'Other.java').write_text('package demo; public class Other { public void work() {} }')
    build(platform, space)
    source.write_text('package demo; public class Entry { public void hello() { hello(); } }')
    job, generation = build(platform, space)
    assert job['incremental']['code_graph_mode'] == 'files'
    assert job['incremental']['code_graph_files'] == 1
    saved = snapshot(generation)
    edges = graph_snapshot(generation)
    with closing(sqlite3.connect(generation / 'code-graph.db')) as db:
        db.execute('DROP TABLE cg_units')
        db.commit()
    source.write_text(source.read_text() + ' ')
    job, rebuilt = build(platform, space)
    assert job['incremental']['code_graph_mode'] == 'full'
    assert snapshot(rebuilt)['cg_edges'] == saved['cg_edges']
    assert graph_snapshot(rebuilt) == edges


def test_benchmark_supports_legacy_and_compact_inputs(tmp_path):
    from scripts.bench_edge_dictionary import measure

    reports = []
    for compact in (False, True):
        path = tmp_path / f'{compact}.db'
        with RuntimeStore(path) as graph:
            with graph.rebuild_stream(compact=compact) as (_, edges):
                edges.extend(GraphEdge(key, 'a', 'b', 'REF') for key in ('REF:a->b', '', 'custom', 'other'))
        before = path.read_bytes()
        reports.append(measure(path))
        assert reports[-1]['edges'] == 4 and reports[-1]['round_trip']
        assert measure(path, stride=2)['edges'] == 2
        assert path.read_bytes() == before
    assert reports[0]['compact_bytes'] == reports[1]['compact_bytes']


def test_deleted_endpoints_keep_only_referenced_names(tmp_path):
    with RuntimeStore(tmp_path / 'graph.db') as graph:
        with graph.rebuild_stream(compact=True) as (_, edges):
            edges.extend(GraphEdge(k, k[0], k[1], 'REF') for k in ('ab', 'bc'))
        db = graph.connect()
        db.execute("DELETE FROM edges WHERE source_id='a'")
        assert sorted(r[0] for r in db.execute('SELECT external FROM edge_names')) == ['b', 'c']
        db.execute("DELETE FROM edges")
        assert db.execute('SELECT count(*) FROM edge_names').fetchone()[0] == 0
