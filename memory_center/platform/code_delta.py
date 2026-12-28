"""Private generation deltas for stable declaration surfaces."""
import hashlib
import json
import sqlite3
import zlib
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from memory_center.platform.incremental_index import _clone_snapshot


class InvalidBaseline(Exception):
    """The old resolver context cannot prove that other callers remain valid."""


def resolver_rows(units, symbols, coverage):
    declarations = defaultdict(list)
    for symbol in symbols:
        # Include duplicates: removing an overload can disambiguate a call.
        declarations[symbol['path']].append((symbol['id'], symbol['name'], symbol['parent']))
    for path, unit in units.items():
        context = dict(language=unit.language, module=unit.module, imports=list(unit.imports),
                       raw={k: unit.raw[k] for k in ('inheritance', 'exports', 'reexports', 'import_bindings')
                            if k in unit.raw})
        data = json.dumps(context, sort_keys=True, separators=(',', ':')).encode()
        surface = hashlib.sha256(data + json.dumps(declarations[path]).encode()).digest()
        yield (path, unit.language, coverage[path]['hash'], coverage[path]['status'], len(declarations[path]),
               surface, zlib.compress(data, 1))


def resolver_context(db, changed, digests, rows, decode, edited):
    """Provide declarations and imports, never replay calls from unchanged files."""
    summary = json.loads(db.execute("SELECT value FROM cg_meta WHERE key='coverage_summary'").fetchone()[0])
    if len(rows) != len(changed):
        raise InvalidBaseline
    state = {row['path']: row for row in db.execute('SELECT path,language,digest,status,declarations,surface FROM cg_units')}
    if len(state) != summary['files'] or set(state) != set(digests):
        raise InvalidBaseline
    if any(old['digest'] != digests[path] for path, old in state.items() if path not in changed):
        raise InvalidBaseline
    # SQLite merges duplicate declaration IDs. Re-resolve from source when
    # that would hide ambiguity or when the old file was not fully parsed.
    if any(state[path]['surface'] != surface or state[path]['status'] != status
           for path, _, _, status, _, surface, _ in rows):
        raise InvalidBaseline
    for table, key in [('cg_symbols', 'symbol_count'), ('cg_edges', 'resolved_calls'),
                       ('cg_unresolved', 'unresolved_calls')]:
        if db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] != summary[key]:
            raise InvalidBaseline
    languages = {row[1] for row in rows}
    web = {'javascript', 'typescript', 'tsx', 'vue'}
    if languages & web:
        languages.update(web)
    marks = ','.join('?' for _ in languages)
    # Resolve Java calls without loading every class when the edited classes
    # have no bases. Only qualified calls can then leave the edited files.
    # A name with a receiver is normalized by the same rules as the resolver.
    if languages == {'java'} and not any(unit.raw.get('inheritance') for unit in edited.values()):
        names = set()
        for unit in edited.values():
            for call in unit.calls:
                text, receiver = call.callee_text, call.receiver_text
                if receiver:
                    names.add(text.removeprefix(receiver + '.'))
                elif '.' in text:
                    names.add(text.rsplit('.', 1)[-1])
        if len(names) <= 500:
            if sum(row['declarations'] for row in state.values()) != summary['symbol_count']:
                # A duplicate in another language family cannot affect Java.
                count = db.execute("SELECT count(*) FROM cg_symbols WHERE language='java'").fetchone()[0]
                if count != sum(row['declarations'] for row in state.values() if row['language'] == 'java'):
                    raise InvalidBaseline
            placeholders = ','.join('?' for _ in names)
            symbols = [decode(row) for row in db.execute(
                f"SELECT * FROM cg_symbols WHERE language='java' AND type='Function' AND name IN ({placeholders})",
                tuple(names)) if row['path'] not in changed] if names else []
            return {}, symbols, {path for path, row in state.items() if row['status'] != 'parsed'}
    units = {}
    for path, payload in db.execute(f'SELECT path,payload FROM cg_units WHERE language IN ({marks})', tuple(languages)):
        if path not in changed:
            units[path] = SimpleNamespace(**json.loads(zlib.decompress(payload)))
    symbols = [decode(row) for row in db.execute(f'SELECT * FROM cg_symbols WHERE language IN ({marks})',
                                                 tuple(languages)) if row['path'] not in changed]
    # Only this resolver's language family participates in binding. A duplicate
    # in another family cannot affect this edit. Check each file separately so
    # missing and excess declarations in different files never cancel out.
    from collections import Counter
    counts = Counter(symbol['path'] for symbol in symbols)
    for path, row in state.items():
        if row['language'] in languages and path not in changed and row['declarations'] != counts[path]:
            raise InvalidBaseline
    for path in changed:
        if state[path]['declarations'] != db.execute(
                'SELECT count(*) FROM cg_symbols WHERE path=?', (path,)).fetchone()[0]:
            raise InvalidBaseline
    return units, symbols, {path for path in units if state[path]['status'] != 'parsed'}


def write_delta(source, directory, graph, write_graph, summarize):
    """Merge a small graph into a private copy; never attach a writable baseline."""
    from tempfile import TemporaryDirectory

    target = directory / '.tmp-delta.db'
    with TemporaryDirectory(dir=directory) as temp:
        patch = write_graph(Path(temp), graph)
        cloned = _clone_snapshot(source, target)
        with closing(sqlite3.connect(target)) as db:
            if not cloned:
                with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as old:
                    old.backup(db)
            db.execute('ATTACH DATABASE ? AS patch', (patch.as_uri() + '?mode=ro',))
            summary = json.loads(db.execute("SELECT value FROM main.cg_meta WHERE key='coverage_summary'").fetchone()[0])
            paths = 'SELECT path FROM patch.cg_units'
            previous = [{'callee': c, 'reason': r, 'path': path} for c, r, path in db.execute(
                f'SELECT callee,reason,path FROM main.cg_unresolved WHERE path IN ({paths})')]
            prior = summarize(dict(coverage={}, symbols=[], edges=[], unresolved=previous))
            current = summarize(graph)
            for key in ('estimated_external_calls', 'estimated_internal_unresolved', 'unresolved_calls'):
                summary[key] += current[key] - prior[key]
            db.execute('BEGIN')
            for table in ('cg_symbols', 'cg_edges', 'cg_unresolved', 'cg_units'):
                removed = db.execute(f'DELETE FROM main.{table} WHERE path IN ({paths})').rowcount
                added = db.execute(f'INSERT INTO main.{table} SELECT * FROM patch.{table}').rowcount
                if table == 'cg_edges':
                    summary['resolved_calls'] += added - removed
                if table == 'cg_symbols' and added != removed:
                    raise InvalidBaseline
            # The primary index is ordered by name. Delete old pairs by their
            # exact key to avoid scanning every pending call in the workspace.
            db.executemany('DELETE FROM main.cg_pending_refs WHERE name=? AND file_id='
                           '(SELECT file_id FROM main.cg_pending_files WHERE path=?)',
                           {(r['callee'].rsplit('.', 1)[-1], r['path']) for r in previous})
            db.execute(f'DELETE FROM main.cg_pending_files WHERE path IN ({paths})')
            db.execute('INSERT INTO main.cg_pending_files(path) SELECT path FROM patch.cg_pending_files')
            db.execute('''INSERT INTO main.cg_pending_refs SELECT p.name,f.file_id FROM patch.cg_pending p
                          JOIN main.cg_pending_files f ON f.path=p.path''')
            db.executemany('UPDATE main.cg_meta SET value=? WHERE key=?',
                           [(json.dumps(summary, ensure_ascii=False), 'coverage_summary'),
                            (str(int(bool(summary['unresolved_calls']))), 'has_unresolved')])
            db.commit()
    target.replace(directory / 'code-graph.db')
    return summary
