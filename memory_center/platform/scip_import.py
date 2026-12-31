"""SCIP 编译器索引导入适配器 / Optional SCIP compiler-index importer.

Accepts a bounded JSON export matching the SCIP logical schema:
  {
    "tool": {"name": "scip-java", "version": "..."},
    "documents": [
      {
        "relative_path": "src/App.java",
        "language": "java",
        "symbols": [{"symbol": "com/example/App#run().", "display_name": "run", "kind": "method", "line": 12}],
        "occurrences": [{"symbol": "com/example/Helper#call().", "line": 14, "enclosing_symbol": "com/example/App#run().", "roles": ["reference"]}]
      }
    ]
  }

Compiler-emitted references are persisted as high-confidence facts
(`evidence='scip_compiler'`, `confidence=1.0`) in a dedicated workspace file
without modifying heuristic index outputs.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from memory_center.core.foundation.catalog import CatalogError

MAX_SCIP_DOCUMENTS = 5000
MAX_SCIP_SYMBOLS = 200_000
MAX_SCIP_REFERENCES = 500_000


def _validate_rel_path(value: str) -> str:
    text = str(value or '').replace('\\', '/').strip()
    if not text or text.startswith('/') or '..' in text.split('/'):
        raise CatalogError('SCIP_INVALID', f'Invalid relative_path: {value!r}')
    return text


def normalize_scip_payload(payload: dict) -> tuple[dict, list[tuple], list[tuple]]:
    if not isinstance(payload, dict):
        raise CatalogError('SCIP_INVALID', 'SCIP payload must be a JSON object')
    documents = payload.get('documents')
    if not isinstance(documents, list):
        raise CatalogError('SCIP_INVALID', 'SCIP payload requires a documents array')
    if len(documents) > MAX_SCIP_DOCUMENTS:
        raise CatalogError('SCIP_LIMIT_EXCEEDED', f'documents exceeds limit ({MAX_SCIP_DOCUMENTS})')
    tool = payload.get('tool') if isinstance(payload.get('tool'), dict) else {}
    symbols: list[tuple] = []
    references: list[tuple] = []
    for doc in documents:
        if not isinstance(doc, dict):
            raise CatalogError('SCIP_INVALID', 'Each document entry must be an object')
        rel = _validate_rel_path(doc.get('relative_path', ''))
        language = str(doc.get('language') or '').strip()[:40]
        for sym in doc.get('symbols') or []:
            if not isinstance(sym, dict) or not sym.get('symbol'):
                continue
            symbols.append((
                str(sym['symbol'])[:500],
                str(sym.get('display_name') or sym['symbol'])[:200],
                str(sym.get('kind') or 'symbol')[:60],
                rel,
                language,
                max(0, int(sym.get('line') or 0)),
            ))
            if len(symbols) > MAX_SCIP_SYMBOLS:
                raise CatalogError('SCIP_LIMIT_EXCEEDED', f'symbols exceeds limit ({MAX_SCIP_SYMBOLS})')
        for occ in doc.get('occurrences') or []:
            if not isinstance(occ, dict) or not occ.get('symbol') or not occ.get('enclosing_symbol'):
                continue
            roles = occ.get('roles') or ['reference']
            if 'definition' in roles and 'reference' not in roles:
                continue
            references.append((
                str(occ['enclosing_symbol'])[:500],
                str(occ['symbol'])[:500],
                rel,
                max(0, int(occ.get('line') or 0)),
                'scip_compiler',
                1.0,
            ))
            if len(references) > MAX_SCIP_REFERENCES:
                raise CatalogError('SCIP_LIMIT_EXCEEDED', f'references exceeds limit ({MAX_SCIP_REFERENCES})')
    meta = {
        'tool_name': str(tool.get('name') or 'unknown')[:80],
        'tool_version': str(tool.get('version') or '')[:40],
        'documents': len(documents),
        'symbols': len(symbols),
        'references': len(references),
    }
    return meta, symbols, references


def import_scip_index(data_dir: Path, workspace_id: str, payload: dict) -> dict:
    """Persist normalized compiler facts into `<data_dir>/workspaces/<id>/scip-facts.db`."""
    meta, symbols, references = normalize_scip_payload(payload)
    target_dir = Path(data_dir) / 'workspaces' / workspace_id
    target_dir.mkdir(parents=True, exist_ok=True)
    db_path = target_dir / 'scip-facts.db'
    tmp_path = target_dir / 'scip-facts.db.tmp'
    if tmp_path.exists():
        tmp_path.unlink()
    conn = sqlite3.connect(tmp_path)
    try:
        conn.execute('CREATE TABLE scip_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        conn.execute('''CREATE TABLE scip_symbols (
            symbol TEXT PRIMARY KEY, display_name TEXT NOT NULL, kind TEXT NOT NULL,
            path TEXT NOT NULL, language TEXT NOT NULL, line INTEGER NOT NULL)''')
        conn.execute('''CREATE TABLE scip_references (
            source_symbol TEXT NOT NULL, target_symbol TEXT NOT NULL,
            path TEXT NOT NULL, line INTEGER NOT NULL,
            evidence TEXT NOT NULL, confidence REAL NOT NULL)''')
        conn.execute('CREATE INDEX scip_ref_source ON scip_references(source_symbol)')
        conn.execute('CREATE INDEX scip_ref_target ON scip_references(target_symbol)')
        conn.execute('CREATE INDEX scip_sym_name ON scip_symbols(display_name)')
        conn.execute('INSERT INTO scip_meta VALUES(?,?)', ('summary', json.dumps(meta, ensure_ascii=False)))
        conn.executemany(
            'INSERT OR REPLACE INTO scip_symbols VALUES(?,?,?,?,?,?)',
            symbols,
        )
        conn.executemany(
            'INSERT INTO scip_references VALUES(?,?,?,?,?,?)',
            references,
        )
        conn.commit()
    finally:
        conn.close()
    tmp_path.replace(db_path)
    return {'workspace_id': workspace_id, **meta, 'evidence': 'scip_compiler', 'confidence': 1.0}


def query_scip_facts(data_dir: Path, workspace_id: str, symbol: str, limit: int = 20) -> dict | None:
    """Return compiler-verified callers/callees if a SCIP index exists for the workspace."""
    db_path = Path(data_dir) / 'workspaces' / workspace_id / 'scip-facts.db'
    if not db_path.is_file():
        return None
    limit = max(1, min(100, int(limit)))
    conn = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    try:
        meta_row = conn.execute("SELECT value FROM scip_meta WHERE key='summary'").fetchone()
        meta = json.loads(meta_row[0]) if meta_row else {}
        matched = conn.execute(
            'SELECT symbol,display_name,kind,path,language,line FROM scip_symbols '
            'WHERE symbol=? OR display_name=? LIMIT ?',
            (symbol, symbol, limit),
        ).fetchall()
        sym_ids = [r[0] for r in matched] or [symbol]
        marks = ','.join('?' for _ in sym_ids)
        callers = conn.execute(
            f'SELECT source_symbol,target_symbol,path,line,evidence,confidence FROM scip_references '
            f'WHERE target_symbol IN ({marks}) LIMIT ?',
            (*sym_ids, limit),
        ).fetchall()
        callees = conn.execute(
            f'SELECT source_symbol,target_symbol,path,line,evidence,confidence FROM scip_references '
            f'WHERE source_symbol IN ({marks}) LIMIT ?',
            (*sym_ids, limit),
        ).fetchall()
    finally:
        conn.close()
    return {
        'meta': meta,
        'symbols': [
            dict(symbol=r[0], display_name=r[1], kind=r[2], path=r[3], language=r[4], line=r[5])
            for r in matched
        ],
        'callers': [
            dict(source=r[0], target=r[1], path=r[2], line=r[3], evidence=r[4], confidence=r[5])
            for r in callers
        ],
        'callees': [
            dict(source=r[0], target=r[1], path=r[2], line=r[3], evidence=r[4], confidence=r[5])
            for r in callees
        ],
    }
