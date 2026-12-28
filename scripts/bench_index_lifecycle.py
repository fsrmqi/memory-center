"""Isolated SQLite index lifecycle check. Run with python -m scripts.bench_index_lifecycle."""
import argparse
import json
import statistics
import tempfile
import time
from collections import defaultdict
from pathlib import Path

from fastapi.testclient import TestClient

from memory_center.platform.jobs import run_index
from memory_center.platform.project_embedding import ProjectEmbedding
from memory_center.platform.storage_maintenance import StorageMaintenance
from memory_center.service.app import create_service_app
from memory_center.service.config import ServiceConfig


def exercise(directory, files, rounds):
    root = directory / 'demo'
    root.mkdir()
    (root / 'pom.xml').write_text('<project/>')
    for index in range(files):
        (root / f'C{index}.java').write_text(f'package demo; public class C{index} {{ void test() {{}} }}')
    app = create_service_app(ServiceConfig(directory / 'service'))
    samples = defaultdict(list)
    with TestClient(app, base_url='http://localhost') as client:
        result = client.post('/api/v1/workspaces', json={'name': 'demo', 'root': str(root)})
        result.raise_for_status()
        space = result.json()
        wid = space['workspace_id']
        platform = app.state.platform
        embedding = ProjectEmbedding(platform)
        embedding.configure(wid, 'off', embedding.settings(wid)['revision'])
        policy = StorageMaintenance(platform)
        policy.configure(wid, 0, policy.settings(wid)['revision'], automatic=True)

        def build(label):
            started = time.monotonic()
            job = platform.store.create('job', {'workspace_id': wid, 'status': 'running',
                                               'config_version': space['config_version']})
            run_index(platform.store.db.data_dir, '', space, job['id'])
            completed = platform.store.get('job', job['id'])
            samples[label].append(round(time.monotonic() - started, 3))
            assert completed['status'] == 'succeeded', completed.get('error')
            assert completed['embedding_mode'] == 'off'
            assert not completed.get('retention', {}).get('error')
            active = Path(platform.store.get('index', wid)['workspace_file']).parent
            assert list(active.parent.iterdir()) == [active]
            with platform.store.db.connection() as db:
                chunks = db.execute('SELECT count(*),count(distinct id) FROM chunks').fetchone()
                fts = db.execute('SELECT count(*),count(distinct chunk_id) FROM chunk_fts').fetchone()
                assert chunks[0] == chunks[1] == fts[0] == fts[1]
                assert not db.execute('SELECT id FROM chunks EXCEPT SELECT chunk_id FROM chunk_fts').fetchone()
            return completed['incremental']

        build('initial')
        for iteration in range(rounds):
            assert build('unchanged')['fast_path']
            for size in (1, 10, min(files, 50)):
                for index in range(size):
                    with (root / f'C{index}.java').open('a') as stream:
                        stream.write(f'\n// edit {iteration} group {size}')
                assert build(f'edit_{size}')['modified_files'] == size
            path = root / 'Extra.java'
            path.write_text('package demo; class Extra {} // probeextrafile')
            assert build('add')['added_files'] == 1
            path = path.rename(root / 'Moved.java')
            assert build('move')['moved_candidates'] == 1
            path.unlink()
            assert build('delete')['deleted_files'] == 1
            assert not platform.lookup(platform.administrator(), wid, 'probeextrafile', 'keyword')['items']
        print(json.dumps({k: dict(samples=len(v), median_s=statistics.median(v), max_s=max(v))
                          for k, v in samples.items()}, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--files', type=int, default=300)
    parser.add_argument('--rounds', type=int, default=3)
    args = parser.parse_args()
    if args.files < 50 or args.rounds < 1:
        parser.error('Use at least 50 files and one round')
    with tempfile.TemporaryDirectory() as temp:
        exercise(Path(temp), args.files, args.rounds)
