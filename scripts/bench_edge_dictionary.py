"""Read-only graph input → private temporary SQLite production edge layout.

Compare physical edge storage with the same three traversal indexes. No edge
identifiers, metadata or workspace names are emitted. NOT a schema migration.
"""
import argparse
import json
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path


def measure(source: Path, *, stride: int = 1):
    if __name__ == '__main__' and not __package__:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from memory_center.core.storage.compact_edges import edge_writer, index_edges, reset_edges

    if stride < 1:
        raise ValueError('stride must be positive')
    with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(
            Path(tmp, 'trial.db').as_uri(), uri=True)) as db:
        db.execute('ATTACH DATABASE ? AS live', (source.resolve().as_uri() + '?mode=ro',))
        db.execute('PRAGMA temp_store=FILE')
        db.execute('PRAGMA cache_size=-16384')
        db.execute('BEGIN')
        db.execute('''CREATE TABLE original(id TEXT PRIMARY KEY, source_id TEXT NOT NULL,
                   target_id TEXT NOT NULL, type TEXT NOT NULL, confidence REAL, metadata_json TEXT)''')
        start = time.perf_counter()
        if stride == 1:
            db.execute('INSERT INTO original SELECT * FROM live.edges ORDER BY id')
        else:
            db.execute("""INSERT INTO original SELECT id,source_id,target_id,type,confidence,metadata_json
                        FROM (SELECT *,row_number() OVER () AS n FROM live.edges)
                        WHERE n % ? = 0 ORDER BY id""", (stride,))
        for name, columns in [('forward', 'source_id,type'), ('reverse', 'target_id,type'), ('kind', 'type')]:
            db.execute(f'CREATE INDEX {name} ON original({columns})')
        baseline_seconds = time.perf_counter() - start
        start = time.perf_counter()
        db.execute('CREATE TABLE main.edges(id TEXT PRIMARY KEY)')
        reset_edges(db)
        edge_writer(db)(db.execute('SELECT * FROM original'))
        index_edges(db)
        compact_seconds = time.perf_counter() - start
        count = db.execute('SELECT count(*) FROM original').fetchone()[0]
        if not count:
            raise ValueError('empty sample')
        # Compare every field, including opaque IDs and evidence, using indexed lookups.
        if db.execute('SELECT count(*) FROM main.edges').fetchone()[0] != count or db.execute("""
              SELECT 1 FROM main.edges r LEFT JOIN original o ON o.id=r.id
              WHERE o.id IS NULL OR (o.source_id,o.target_id,o.type,o.confidence,o.metadata_json)
              IS NOT (r.source_id,r.target_id,r.type,r.confidence,r.metadata_json) LIMIT 1""").fetchone():
            raise ValueError('edge round trip failed')
        sizes = dict(db.execute("SELECT name,pgsize FROM dbstat('main') WHERE aggregate=1"))
        before = sum(sizes[name] for name in ('original', 'sqlite_autoindex_original_1', 'forward', 'reverse', 'kind'))
        after = sum(size for name, size in sizes.items() if name.startswith(('edge_', 'sqlite_autoindex_edge_')))
        return dict(edges=count, original_bytes=before, compact_bytes=after,
                    saved_fraction=round(1 - after / before, 4), round_trip=True,
                    copy_seconds=round(baseline_seconds, 3), encode_seconds=round(compact_seconds, 3))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    parser.add_argument('--stride', type=int, default=1)
    args = parser.parse_args()
    print(json.dumps(measure(args.database, stride=args.stride)))
