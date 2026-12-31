"""有界 BM25 候选召回、PG 向量检索与 RRF；证据按主体过滤。"""
import collections
import heapq
import json
import math
import os
import re
from datetime import datetime, timezone

from memory_center.core.foundation.catalog import CatalogError
from memory_center.platform.embeddings import Embedder
from memory_center.platform.project_embedding import effective_embedding_mode, embedding_settings
from memory_center.platform.reranking import Reranker


def sqlite_vector_limit():
    try:
        value = int(os.environ.get('MEMORY_CENTER_SQLITE_VECTOR_SCAN_LIMIT', '5000'))
        if value < 0:
            raise ValueError()
        return value
    except ValueError as error:
        raise CatalogError('VECTOR_CONFIG_INVALID', 'SQLite 向量扫描上限须为非负整数，0 表示不限制') from error


_CAMEL_BOUNDARY = re.compile(r'(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])')


def split_identifier_parts(ident: str) -> list[str]:
    """Split camelCase / PascalCase / snake_case identifiers into lowercase sub-tokens."""
    parts: list[str] = []
    for seg in ident.split('_'):
        if not seg:
            continue
        for piece in _CAMEL_BOUNDARY.split(seg):
            low = piece.lower()
            if len(low) >= 2:
                parts.append(low)
    return parts


def tokens(text):
    raw_latin = re.findall(r'[a-zA-Z0-9_]+', text)
    latin = [item.lower() for item in raw_latin]
    subtokens = []
    for item in raw_latin:
        if '_' in item or any(c.isupper() for c in item[1:]):
            parts = split_identifier_parts(item)
            lower_full = item.lower()
            for part in parts:
                if part != lower_full:
                    subtokens.append(part)
    chinese = re.findall(r'[\u3400-\u9fff]+', text)
    cjk_grams = [part[i:i + 2] for part in chinese for i in range(max(1, len(part) - 1))]
    return latin + subtokens + cjk_grams


def query_tokens(text):
    """Query-side tokenization without sub-token OR expansion to avoid false matches."""
    latin = re.findall(r'[a-zA-Z0-9_]+', text.lower())
    chinese = re.findall(r'[\u3400-\u9fff]+', text)
    return latin + [part[i:i + 2] for part in chinese for i in range(max(1, len(part) - 1))]


def initialize_terms(database):
    with database.connection(True) as connection:
        connection.execute('''CREATE TABLE IF NOT EXISTS chunk_terms(
            chunk_id TEXT NOT NULL,workspace_id TEXT NOT NULL,generation TEXT NOT NULL,
            term TEXT NOT NULL,frequency INTEGER NOT NULL,PRIMARY KEY(chunk_id,term))''')
        connection.execute('CREATE INDEX IF NOT EXISTS chunk_terms_query ON chunk_terms(workspace_id,generation,term)')
        if not database.url:
            connection.execute('''CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(
                chunk_id UNINDEXED, workspace_id UNINDEXED, generation UNINDEXED, content,
                tokenize="unicode61 tokenchars '_'")''')


TERM_BATCH_SIZE = 50_000
FTS_BATCH_SIZE = 5_000


def has_chunk_fts(connection):
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunk_fts'"
    ).fetchone() is not None


def has_chunk_terms(connection):
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunk_terms'"
    ).fetchone() is not None


def _cleanup_legacy_chunk_terms(connection, workspace_id):
    if has_chunk_terms(connection):
        if connection.execute(
            'SELECT 1 FROM chunk_terms WHERE workspace_id=? LIMIT 1', (workspace_id,)
        ).fetchone() is not None:
            connection.execute('DELETE FROM chunk_terms WHERE workspace_id=?', (workspace_id,))


def ensure_chunk_fts(connection):
    if not has_chunk_fts(connection):
        connection.execute('''CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(
            chunk_id UNINDEXED, workspace_id UNINDEXED, generation UNINDEXED, content,
            tokenize="unicode61 tokenchars '_'")''')


def prepare_fts_rows(workspace_id, generation, chunks, *, skip_ids=None, known_lengths=None):
    """在写锁外预分词并生成 FTS5 写入行，支持跳过内容未变的确定性 chunk_id。"""
    rows = []
    skip = skip_ids or ()
    lengths = known_lengths or {}
    for chunk in chunks:
        chunk_id = chunk['id']
        if chunk_id in skip and chunk_id in lengths:
            chunk['metadata']['length'] = lengths[chunk_id]
            continue
        toks = tokens(chunk['content'])
        chunk['metadata']['length'] = len(toks)
        if chunk_id not in skip:
            rows.append((chunk_id, workspace_id, generation, ' '.join(toks)))
    return rows


def write_prepared_fts(connection, workspace_id, prepared_rows):
    ensure_chunk_fts(connection)
    connection.execute('DELETE FROM chunk_fts WHERE workspace_id=?', (workspace_id,))
    _cleanup_legacy_chunk_terms(connection, workspace_id)
    for offset in range(0, len(prepared_rows), FTS_BATCH_SIZE):
        connection.executemany(
            'INSERT INTO chunk_fts(chunk_id, workspace_id, generation, content) VALUES(?,?,?,?)',
            prepared_rows[offset:offset + FTS_BATCH_SIZE],
        )


def write_delta_fts(connection, workspace_id, generation, new_ids, prepared_rows):
    """增量同步 FTS5：仅删除失效行与插入新增行，内容未变的分块零重写。

    确定性 chunk_id 已包含 workspace_id、source_id 与 content 哈希；只要 ID 相同，
    FTS5 中已有分词载荷必定字节等价。查询侧以 chunks.generation 为快照边界，
    同一写事务内原子提交，因此无需重写未变行的 generation 列。
    """
    ensure_chunk_fts(connection)
    _cleanup_legacy_chunk_terms(connection, workspace_id)
    current_rows = connection.execute(
        'SELECT rowid, chunk_id FROM chunk_fts WHERE workspace_id=?', (workspace_id,)
    ).fetchall()
    current_ids = {row[1] for row in current_rows}
    kept_ids = current_ids & new_ids
    obsolete_rowids = [(row[0],) for row in current_rows if row[1] not in new_ids]
    # chunk_id 是 FTS5 UNINDEXED 列，按 chunk_id 删除会退化为 O(M×N) 全表扫描；
    # 完全不相交（如旧随机 ID 首次迁移）时单次按 workspace_id 清空，否则严格按主键 rowid 删除（O(log N)）。
    if current_rows and not kept_ids and len(prepared_rows) == len(new_ids):
        connection.execute('DELETE FROM chunk_fts WHERE workspace_id=?', (workspace_id,))
        to_insert = prepared_rows
    else:
        if obsolete_rowids:
            for offset in range(0, len(obsolete_rowids), FTS_BATCH_SIZE):
                connection.executemany(
                    'DELETE FROM chunk_fts WHERE rowid=?',
                    obsolete_rowids[offset:offset + FTS_BATCH_SIZE],
                )
        to_insert = [row for row in prepared_rows if row[0] not in current_ids]
    if to_insert:
        for offset in range(0, len(to_insert), FTS_BATCH_SIZE):
            connection.executemany(
                'INSERT INTO chunk_fts(chunk_id, workspace_id, generation, content) VALUES(?,?,?,?)',
                to_insert[offset:offset + FTS_BATCH_SIZE],
            )
    return kept_ids


def prepare_terms(workspace_id, generation, chunks):
    """在获取 SQLite 写锁之前完成分词与词频统计，缩短发布事务的持锁时间。"""
    rows = []
    for chunk in chunks:
        counts = collections.Counter(tokens(chunk['content']))
        chunk['metadata']['length'] = sum(counts.values())
        chunk_id = chunk['id']
        rows.extend((chunk_id, workspace_id, generation, term, frequency)
                    for term, frequency in counts.items())
    return rows


def write_prepared_terms(connection, workspace_id, prepared_rows):
    connection.execute('DELETE FROM chunk_terms WHERE workspace_id=?', (workspace_id,))
    for offset in range(0, len(prepared_rows), TERM_BATCH_SIZE):
        connection.executemany(
            'INSERT INTO chunk_terms VALUES(?,?,?,?,?)',
            prepared_rows[offset:offset + TERM_BATCH_SIZE],
        )


def index_terms(connection, workspace_id, generation, chunks):
    prepared = prepare_terms(workspace_id, generation, chunks)
    write_prepared_terms(connection, workspace_id, prepared)


class Retrieval:
    def __init__(self, store, knowledge):
        self.store, self.knowledge = store, knowledge

    def search(self, workspace, actor, query, mode='hybrid', limit=10):
        if not query.strip() or len(query) > 1000 or mode not in {'keyword', 'vector', 'hybrid'} or not 1 <= limit <= 50:
            raise CatalogError('QUERY_INVALID', '查询内容、模式或数量无效')
        workspace_id = workspace['workspace_id']
        try:
            index = self.store.get('index', workspace_id)
        except CatalogError:
            return {'state': 'NOT_INDEXED', 'items': [], 'negative_claim_allowed': False}
        if index['config_version'] != workspace['config_version']:
            return {'state': 'STALE', 'items': [], 'negative_claim_allowed': False}
        # Code-only hits and empty queries do not need the project knowledge corpus.
        live, replaced = None, set()

        def visible(row):
            nonlocal live, replaced
            metadata = json.loads(row['metadata'])
            if metadata.get('kind') != 'code':
                if live is None:
                    live = {item['id']: item for _, item in self.knowledge.active(workspace_id)}
                    replaced = {item['replaces'] for item in live.values() if item.get('replaces')}
                current = live.get(row['source_id'])
                if not current or current['revision'] != metadata['source_revision'] or current['id'] in replaced:
                    return False
                if current.get('expires_at') and datetime.fromisoformat(current['expires_at']) < datetime.now(timezone.utc):
                    return False
                if metadata.get('kind') == 'memory' and current['owner'] not in {actor.id, 'admin'}:
                    return False
            return True

        keyword_rows, vector_rows = [], []
        generation = index.get('chunk_generation', index['generation'])
        with self.store.db.connection() as connection:
            if mode != 'vector':
                terms = sorted(set(query_tokens(query)))[:40]
                if terms:
                    if not self.store.db.url and index.get('term_backend') == 'fts5' and has_chunk_fts(connection):
                        match_expr = ' OR '.join(f'"{term}"' for term in terms)
                        rows = connection.execute(
                            '''SELECT c.id, c.workspace_id, c.generation, c.source_id, c.content, c.metadata,
                                      bm25(chunk_fts) AS fts_score
                               FROM chunk_fts
                               JOIN chunks c ON c.id = chunk_fts.chunk_id
                               WHERE chunk_fts MATCH ?
                                 AND chunk_fts.workspace_id = ?
                                 AND c.workspace_id = ?
                                 AND c.generation = ?
                               ORDER BY bm25(chunk_fts), c.id
                               LIMIT 500''',
                            (match_expr, workspace_id, workspace_id, generation),
                        ).fetchall()
                        keyword_rows = [row for row in rows if visible(row)][:100]
                    else:
                        marks = ','.join('?' for _ in terms)
                        params = (workspace_id, generation, *terms)
                        counts = {row[0]: row[1] for row in connection.execute(
                            f'''SELECT term,count(*) FROM chunk_terms WHERE workspace_id=? AND generation=?
                                AND term IN ({marks}) GROUP BY term''', params).fetchall()}
                        # SQLite reads a single snapshot. Changing join order on a truncated
                        # candidate set could drop rare terms, so retain the original plan there.
                        scope = ''
                        if not self.store.db.url and sum(counts.values()) <= 2000:
                            scope = ' AND t.workspace_id=c.workspace_id AND t.generation=c.generation'
                        rows = connection.execute(f'''SELECT c.*,t.term,t.frequency FROM chunks c JOIN chunk_terms t ON c.id=t.chunk_id
                            WHERE c.workspace_id=? AND c.generation=? AND t.term IN ({marks}){scope} LIMIT 2000''',
                                                  params).fetchall()
                        n = max(1, index['chunk_count'])
                        candidates, scores = {}, collections.defaultdict(float)
                        for term in terms:
                            df = counts.get(term, 0)
                            idf = math.log(1 + (n - df + .5) / (df + .5))
                            for row in rows:
                                if row['term'] == term and visible(row):
                                    candidates[row['id']] = row
                                    length = max(1, json.loads(row['metadata']).get('length', 200))
                                    frequency = row['frequency']
                                    scores[row['id']] += idf * frequency * 2.2 / (frequency + 1.2 * (.25 + .75 * length / max(1, index.get('avg_length', 200))))
                        keyword_rows = sorted(candidates.values(), key=lambda row: (-scores[row['id']], row['id']))[:100]
            settings = self.store.list('model', limit=1)
            embedder = Embedder(settings[0] if settings else {})
            project_settings = embedding_settings(self.store, workspace_id)
            embedding_mode = effective_embedding_mode(project_settings, embedder.enabled)
            vector_enabled = embedding_mode != 'off'
            indexed_mode = index.get('embedding_mode', 'all' if index.get('embedding_profile') else 'off')
            profile_stale = vector_enabled and (index.get('embedding_profile') != embedder.profile or
                indexed_mode == 'off' or (embedding_mode == 'all' and indexed_mode != 'all'))
            kind_field = "metadata::jsonb->>'kind'" if self.store.db.url else "json_extract(metadata,'$.kind')"
            vector_scope = f" AND {kind_field}!='code'" if embedding_mode == 'knowledge' else ''
            if mode != 'keyword' and vector_enabled and not profile_stale:
                vector = embedder.embed([query])[0]
                if self.store.db.url:
                    dimension = len(vector)
                    rows = connection.execute(f'''SELECT * FROM chunks WHERE workspace_id=? AND generation=?
                        AND profile=? AND vector_value IS NOT NULL{vector_scope} ORDER BY vector_value::vector({dimension}) <=> ?::vector({dimension}) LIMIT 200''',
                                              (workspace_id, generation, embedder.profile, str(vector))).fetchall()
                    vector_rows = [row for row in rows if visible(row)][:100]
                else:
                    budget = sqlite_vector_limit()
                    count = connection.execute(f'''SELECT count(*) FROM chunks WHERE workspace_id=? AND generation=? AND profile=?{vector_scope}''',
                                               (workspace_id, generation, embedder.profile)).fetchone()[0]
                    if budget and count > budget:
                        raise CatalogError('VECTOR_BUDGET', '向量分块超过可选 SQLite 扫描上限；可调整 MEMORY_CENTER_SQLITE_VECTOR_SCAN_LIMIT（0 为不限制）或使用 PostgreSQL')
                    rows = connection.execute(f'''SELECT * FROM chunks WHERE workspace_id=? AND generation=? AND profile=?{vector_scope}''',
                                              (workspace_id, generation, embedder.profile))
                    norm = math.sqrt(sum(v * v for v in vector)) or 1

                    def scored_rows():
                        for row in rows:
                            other = json.loads(row['embedding'])
                            if visible(row) and len(other) == len(vector):
                                denom = norm * (math.sqrt(sum(v * v for v in other)) or 1)
                                yield sum(a * b for a, b in zip(vector, other, strict=False)) / denom, row

                    vector_rows = [r for _, r in heapq.nsmallest(100, scored_rows(), key=lambda value: (-value[0], value[1]['id']))]
        # A file delta can retain the physical chunk partition. Never attach
        # old generation labels to hits fetched after a concurrent publication.
        if not self.store.db.url and self.store.get('index', workspace_id)['generation'] != index['generation']:
            return {'state': 'STALE', 'items': [], 'negative_claim_allowed': False}
        if mode == 'vector' and not vector_enabled:
            if project_settings['mode'] == 'off':
                raise CatalogError('VECTOR_DISABLED', '该项目已关闭向量，请使用关键词、符号或调用图查询')
            raise CatalogError('MODEL_NOT_CONFIGURED', '尚未配置嵌入模型')
        fused, rows = collections.defaultdict(float), {}
        query_terms = set(query_tokens(query))
        for ranked in [keyword_rows, vector_rows]:
            for position, row in enumerate(ranked):
                fused[row['id']] += 1 / (60 + position + 1)
                rows[row['id']] = row
        # Field-aware boost: matches in title / symbol / path rank above pure body hits.
        if query_terms:
            for chunk_id, row in rows.items():
                meta = json.loads(row['metadata'])
                field_text = ' '.join(
                    str(meta.get(k) or '') for k in ('title', 'symbol', 'path', 'relative_path')
                )
                if field_text:
                    field_terms = set(tokens(field_text))
                    overlap = len(query_terms & field_terms) / len(query_terms)
                    if overlap > 0:
                        fused[chunk_id] *= 1.0 + 0.35 * overlap
        items = []
        for chunk_id in sorted(rows, key=lambda key: (-fused[key], key))[:min(100, max(limit, limit * 3))]:
            row = rows[chunk_id]
            items.append({'chunk_id': chunk_id, 'content': row['content'][:6000],
                          'source': json.loads(row['metadata']), 'score': round(fused[chunk_id], 6),
                          'generation': index['generation'], 'workspace_id': workspace_id})
        # Recheck evidence only for visible, bounded results from this principal.
        evidence = {i['source']['source_id']: live[i['source']['source_id']] for i in items
                    if live and i['source'].get('kind') == 'memory' and i['source'].get('source_id') in live}
        if evidence:
            self.knowledge._review(workspace_id, evidence.values())
            for item in items:
                note = evidence.get(item['source'].get('source_id'))
                if note and note.get('review_reason'):
                    item.update(freshness='STALE', review_reason=note['review_reason'])
        rerank_settings = self.store.list('rerank_model', limit=1)
        items, reranking = Reranker(rerank_settings[0] if rerank_settings else {}).rank(query, items)
        return {'state': 'FOUND' if items else 'NOT_FOUND', 'items': items[:limit], 'reranking': reranking,
                'vector_enabled': vector_enabled and not profile_stale, 'vector_reindex_required': profile_stale,
                'embedding_mode': embedding_mode, 'generation': index['generation'], 'negative_claim_allowed': False}
