"""Published incremental graphs must agree with a cold build on the same sources."""
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from tests.service import test_platform
from tests.service.test_incremental_index import build
from tests.service.test_project_embedding import settings

service = test_platform.service


def graph_snapshot(directory):
    with closing(sqlite3.connect(directory / 'graph/graph.db')) as db:
        return (
            sorted(db.execute('SELECT id,type,name,file_path FROM nodes')),
            sorted(db.execute('SELECT source_id,target_id,type FROM edges')),
        )


@pytest.mark.parametrize('change', ['add', 'delete', 'move', 'rename_method', 'whitespace', 'rounds'])
def test_three_service_chain_matches_cold(service, change):
    _, _, platform, spaces = service
    space = spaces[0]
    root = Path(space['root'])
    names = ('api', 'caller', 'other')
    for name in names:
        (root / name).mkdir()
    services = [dict(service_id=n, name=n, path=n, type='java', exclude_paths=[]) for n in names]
    space = platform.catalog.update(space['workspace_id'], space['revision'], services=services)
    settings(platform, space['workspace_id'], 'off')
    target = root / 'api/Target.java'
    source = 'package api; public class Target { public void oldOp() {} }'
    if change != 'add':
        target.write_text(source)
    (root / 'caller/Client.java').write_text(
        'package caller; import api.Target; public class Client { private Target target; '
        'public void run() { target.oldOp(); } }')
    (root / 'other/Top.java').write_text(
        'package other; import caller.Client; public class Top { private Client client; '
        'public void top() { client.run(); } }')
    build(platform, space)
    if change == 'delete':
        target.unlink()
    elif change == 'move':
        target.rename(target.with_name('TargetOther.java'))
    elif change == 'rename_method':
        target.write_text(source.replace('oldOp', 'newOp'))
    elif change == 'rounds':
        for text in (source + ' ', source.replace('oldOp', 'newOp'), source):
            target.write_text(text)
            job, _ = build(platform, space)
            assert job['incremental']['mode'] == 'incremental'
        target.write_text(source + '\n')
    else:
        target.write_text(source + ' ')
    job, delta = build(platform, space)
    assert job['incremental']['mode'] == 'incremental'
    if change in ('whitespace', 'rounds'):
        assert job['incremental']['graph_mode'] == 'narrow'
    snapshot = graph_snapshot(delta)
    (delta / 'source-manifest.json').unlink()
    cold_job, cold = build(platform, space)
    assert cold_job['incremental']['mode'] == 'full'
    assert snapshot == graph_snapshot(cold)


@pytest.mark.parametrize('table', ['chunk_fts', 'chunks'])
def test_partial_row_loss_is_repaired(service, table):
    _, _, platform, spaces = service
    if platform.store.db.url:
        pytest.skip('SQLite FTS5 integrity')
    space = spaces[0]
    wid = space['workspace_id']
    settings(platform, wid, 'off')
    (Path(space['root']) / 'Extra.java').write_text('class Extra { void someOperation() {} }')
    build(platform, space)
    with platform.store.db.connection(True) as db:
        expected = set(r[0] for r in db.execute('SELECT id FROM chunks WHERE workspace_id=?', (wid,)))
        assert len(expected) > 1
        db.execute(f'DELETE FROM {table} WHERE rowid=(SELECT min(rowid) FROM {table} WHERE workspace_id=?)', (wid,))
    job, _ = build(platform, space)
    assert not job['incremental'].get('fast_path')
    with platform.store.db.connection() as db:
        for name, key in [('chunks', 'id'), ('chunk_fts', 'chunk_id')]:
            ids = [r[0] for r in db.execute(f'SELECT {key} FROM {name} WHERE workspace_id=?', (wid,))]
            assert sorted(ids) == sorted(expected)
    assert build(platform, space)[0]['incremental']['fast_path']


def test_cyclic_reverse_scope_respects_file_budget(tmp_path):
    from memory_center.core.storage.graph import GraphEdge, GraphNode
    from memory_center.core.storage.workspace import WorkspaceStore
    from memory_center.platform.incremental_index import compute_narrow_graph_paths

    with WorkspaceStore(tmp_path / 'workspace.yaml').memory_backend() as graph:
        graph.bulk_write(
            [GraphNode(n, 'Method', n, file_path=f'./{n}.java') for n in 'abc'],
            [GraphEdge('ab', 'a', 'b', 'CALLS_METHOD'), GraphEdge('ba', 'b', 'a', 'CALLS_METHOD'),
             GraphEdge('bc', 'b', 'c', 'DISPATCHES_TO')],
        )
        assert compute_narrow_graph_paths(graph.db_path, ['a.java']) == ['a.java', 'b.java', 'c.java']
        assert compute_narrow_graph_paths(graph.db_path, ['a.java'], max_affected_files=2) is None


def test_shared_inferred_method_removed_only_after_last_caller(tmp_path):
    from memory_center.core.storage.graph import GraphEdge, GraphNode
    from memory_center.core.storage.workspace import WorkspaceStore

    with WorkspaceStore(tmp_path / 'workspace.yaml').memory_backend() as graph:
        graph.bulk_write(
            [GraphNode('a', 'Method', 'first', file_path='A.java'),
             GraphNode('b', 'Method', 'second', file_path='B.java'),
             GraphNode('target', 'Method', 'external', metadata={'inferred': True})],
            [GraphEdge('a-call', 'a', 'target', 'CALLS_METHOD'),
             GraphEdge('b-call', 'b', 'target', 'CALLS_METHOD')],
        )
        assert graph.remove_by_scope(set(), ['A.java']) == {'a'}
        assert graph.connect().execute("SELECT 1 FROM nodes WHERE id='target'").fetchone()
        assert graph.remove_by_scope(set(), ['B.java']) == {'b', 'target'}
        assert not graph.connect().execute("SELECT 1 FROM nodes WHERE id='target'").fetchone()
