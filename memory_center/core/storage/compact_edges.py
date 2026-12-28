"""Integer endpoints for service graphs, with the existing read-only SQL shape."""
from functools import lru_cache
from hashlib import blake2b


def is_compact(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='view' AND name='edges'").fetchone() is not None


def reset_edges(db):
    """Called only inside a full rebuild transaction, never on a published file."""
    if is_compact(db):
        db.execute('DELETE FROM edge_rows')
        db.execute('DELETE FROM edge_names')
        return
    db.execute('DROP TABLE edges')
    db.execute('CREATE TABLE edge_names(k INTEGER PRIMARY KEY, external TEXT NOT NULL UNIQUE)')
    db.execute('''CREATE TABLE edge_rows(
        token BLOB NOT NULL UNIQUE, src INTEGER NOT NULL, dst INTEGER NOT NULL,
        type TEXT NOT NULL, confidence REAL, metadata_json TEXT, custom_id TEXT)''')
    db.execute("""CREATE VIEW edges AS SELECT
        coalesce(e.custom_id, e.type||':'||s.external||'->'||d.external) AS id,
        s.external AS source_id, d.external AS target_id, e.type, e.confidence, e.metadata_json
        FROM edge_rows e JOIN edge_names s ON s.k=e.src JOIN edge_names d ON d.k=e.dst""")
    # An id can describe a different pair after a partial refresh. Check the actual
    # external id, including arbitrary opaque values, before replacing any row.
    db.execute("""CREATE TRIGGER check_edge_identity BEFORE UPDATE ON edge_rows
        WHEN coalesce(OLD.custom_id, OLD.type||':'||(SELECT external FROM edge_names WHERE k=OLD.src)
             ||'->'||(SELECT external FROM edge_names WHERE k=OLD.dst))
          IS NOT coalesce(NEW.custom_id, NEW.type||':'||(SELECT external FROM edge_names WHERE k=NEW.src)
             ||'->'||(SELECT external FROM edge_names WHERE k=NEW.dst))
        BEGIN SELECT RAISE(ABORT, 'edge identity conflict'); END""")
    db.execute("""CREATE TRIGGER delete_edge INSTEAD OF DELETE ON edges BEGIN
        DELETE FROM edge_rows WHERE src=(SELECT k FROM edge_names WHERE external=OLD.source_id)
            AND dst=(SELECT k FROM edge_names WHERE external=OLD.target_id) AND type=OLD.type
            AND coalesce(custom_id, type||':'||OLD.source_id||'->'||OLD.target_id)=OLD.id;
        DELETE FROM edge_names WHERE external IN (OLD.source_id, OLD.target_id)
            AND NOT EXISTS (SELECT 1 FROM edge_rows WHERE src=edge_names.k)
            AND NOT EXISTS (SELECT 1 FROM edge_rows WHERE dst=edge_names.k);
        END""")


def index_edges(db):
    db.execute('CREATE INDEX IF NOT EXISTS edge_forward ON edge_rows(src,type)')
    db.execute('CREATE INDEX IF NOT EXISTS edge_reverse ON edge_rows(dst,type)')
    db.execute('CREATE INDEX IF NOT EXISTS edge_kind ON edge_rows(type)')


def edge_writer(db):
    """Bound the dictionary cache to this transaction. Keep order across batches."""
    @lru_cache(maxsize=65536)
    def endpoint(name):
        row = db.execute('SELECT k FROM edge_names WHERE external=?', (name,)).fetchone()
        if row:
            return row[0]
        return db.execute('INSERT INTO edge_names(external) VALUES(?)', (name,)).lastrowid

    def encoded(rows):
        for key, src, dst, kind, confidence, meta in rows:
            token = blake2b(key.encode(), digest_size=16).digest()
            custom = None if key == f'{kind}:{src}->{dst}' else key
            yield token, endpoint(src), endpoint(dst), kind, confidence, meta, custom

    def write(rows):
        db.executemany('''INSERT INTO edge_rows VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(token) DO UPDATE SET src=excluded.src,dst=excluded.dst,type=excluded.type,
            confidence=excluded.confidence,metadata_json=excluded.metadata_json,custom_id=excluded.custom_id
            WHERE (src,dst,type,confidence,metadata_json,custom_id) IS NOT
            (excluded.src,excluded.dst,excluded.type,excluded.confidence,excluded.metadata_json,excluded.custom_id)''',
            encoded(rows))
    return write


def incident_edges(ids):
    """Two indexed joins. Suppress self-loops and intra-frontier duplicates."""
    marks = ','.join('?' for _ in ids)
    return (f'(SELECT * FROM edges WHERE source_id IN ({marks}) UNION ALL '
            f'SELECT * FROM edges WHERE target_id IN ({marks}) AND source_id NOT IN ({marks}))',
            [*ids, *ids, *ids])
