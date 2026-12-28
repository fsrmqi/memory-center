"""服务记录、修订与索引发布的事务边界。"""
import json
import math
from datetime import datetime, timezone
from uuid import uuid4

from filelock import FileLock

from memory_center.core.foundation.catalog import CatalogError


def now():
    return datetime.now(timezone.utc).isoformat()


def identity(prefix):
    return prefix + '_' + uuid4().hex


class PlatformStore:
    def __init__(self, database):
        self.db = database

    def get(self, kind, record_id):
        with self.db.connection() as connection:
            row = connection.execute('SELECT payload FROM records WHERE kind=? AND id=?', (kind, record_id)).fetchone()
        if not row:
            raise CatalogError('RECORD_NOT_FOUND', '记录不存在或不属于当前范围')
        return json.loads(row[0])

    def list(self, kind, workspace_id=None, owner=None, limit=100):
        sql = 'SELECT payload FROM records WHERE kind=?'
        args = [kind]
        for column, value in [('workspace_id', workspace_id), ('owner', owner)]:
            if value is not None:
                sql += f' AND {column}=?'
                args.append(value)
        sql += ' ORDER BY updated_at DESC LIMIT ?'
        with self.db.connection() as connection:
            return [json.loads(row[0]) for row in connection.execute(sql, (*args, limit)).fetchall()]

    def list_page(self, kind, page=1, page_size=20, query='', status='', fields=('name',), workspace_id=None):
        def field(name):
            if name not in {'name', 'id', 'workspace_id', 'description', 'relative_path', 'status'}:
                raise ValueError('Unsupported record field')
            return f"payload::jsonb->>'{name}'" if self.db.url else f"json_extract(payload,'$.{name}')"
        where, args = 'kind=?', [kind]
        if workspace_id is not None:
            where += ' AND workspace_id=?'
            args.append(workspace_id)
        if status:
            where += f" AND {field('status')}=?"
            args.append(status)
        if query.strip():
            pattern = '%' + query.lower().strip().replace('!', '!!').replace('%', '!%').replace('_', '!_') + '%'
            where += ' AND (' + ' OR '.join(f"LOWER(COALESCE({field(f)},'')) LIKE ? ESCAPE '!'" for f in fields) + ')'
            args.extend([pattern] * len(fields))
        with self.db.connection() as connection:
            if self.db.url:
                connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            total = connection.execute(f'SELECT COUNT(*) FROM records WHERE {where}', args).fetchone()[0]
            pages = max(1, math.ceil(total / page_size))
            page = min(page, pages)
            rows = connection.execute(f'SELECT payload FROM records WHERE {where} ORDER BY updated_at DESC,id DESC LIMIT ? OFFSET ?',
                                      (*args, page_size, (page - 1) * page_size)).fetchall()
        return {'items': [json.loads(r[0]) for r in rows], 'page': page, 'page_size': page_size, 'pages': pages, 'total': total}

    def _put(self, connection, kind, item):
        connection.execute('''INSERT INTO records VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
            payload=excluded.payload,updated_at=excluded.updated_at''',
                           (item['id'], kind, item.get('workspace_id', ''), item.get('owner', ''),
                            json.dumps(item, ensure_ascii=False), now()))

    def create(self, kind, item):
        item = dict(item, id=item.get('id') or identity(kind), revision=1, created_at=now(), updated_at=now())
        with self.db.connection(True) as connection:
            self._put(connection, kind, item)
        return item

    def update(self, kind, record_id, changes, revision=None):
        with self.db.connection(True) as connection:
            row = connection.execute('SELECT payload FROM records WHERE kind=? AND id=?', (kind, record_id)).fetchone()
            if not row:
                raise CatalogError('RECORD_NOT_FOUND', '记录不存在')
            current = json.loads(row[0])
            if revision is not None and current['revision'] != revision:
                raise CatalogError('REVISION_CONFLICT', '记录已改变，请刷新后重试')
            result = dict(current, **changes)
            result['revision'], result['updated_at'] = current['revision'] + 1, now()
            self._put(connection, kind, result)
            return result

    def delete(self, kind, record_id):
        """删除单条记录；不存在时以 RECORD_NOT_FOUND 明确失败，绝不静默忽略。"""
        with self.db.connection(True) as connection:
            cursor = connection.execute('DELETE FROM records WHERE kind=? AND id=?', (kind, record_id))
            if cursor.rowcount == 0:
                raise CatalogError('RECORD_NOT_FOUND', '记录不存在')
        return {'id': record_id, 'kind': kind, 'deleted': True}

    def finish_running_job(self, job_id, changes):
        """条件更新：仅当任务仍处于 running 状态时才原子转换为 succeeded。

        防止快速复用或发布收尾期间覆盖用户已发出的 cancelled / failed / interrupted 状态。
        返回 ``(是否成功转换, 最新任务记录)``。
        """
        with self.db.connection(True) as connection:
            row = connection.execute("SELECT payload FROM records WHERE kind='job' AND id=?", (job_id,)).fetchone()
            if not row:
                raise CatalogError('RECORD_NOT_FOUND', '记录不存在')
            current = json.loads(row[0])
            if current['status'] != 'running':
                return False, current
            result = dict(current, **changes, status='succeeded', progress=100, finished_at=now())
            result['revision'], result['updated_at'] = current['revision'] + 1, now()
            self._put(connection, 'job', result)
            return True, result

    def audit(self, actor, action, workspace_id='', record_id=''):
        return self.create('audit', {'owner': actor, 'workspace_id': workspace_id,
                                     'action': action, 'target': record_id})

    def generation_lock(self, workspace_id):
        directory = self.db.data_dir / 'workspaces' / workspace_id
        directory.mkdir(parents=True, exist_ok=True)
        return FileLock(str(directory / 'generation.lock'), timeout=120)

    def publish_code_changes(self, baseline, job_id, chunks, workspace_file, paths):
        """Replace only edited sources. Expose the new generation in the same transaction."""
        from memory_center.platform.project_embedding import embedding_settings
        from memory_center.platform.retrieval import prepare_fts_rows

        wid = baseline['workspace_id']
        storage = baseline.get('chunk_generation', baseline['generation'])
        sources = ['code:' + path for path in paths]
        if self.db.url or not sources or len(sources) > 100 or any(
                c['source_id'] not in sources or c['metadata']['kind'] != 'code' for c in chunks):
            raise ValueError('invalid code delta')
        prepared = prepare_fts_rows(wid, storage, chunks)
        marks = ','.join('?' for _ in sources)
        with self.generation_lock(wid), self.db.connection(True) as conn:
            def snapshot(kind, key):
                row = conn.execute('SELECT payload FROM records WHERE kind=? AND id=?', (kind, key)).fetchone()
                return json.loads(row[0]) if row else {}

            job = snapshot('job', job_id)
            if job.get('status') != 'running' or job.get('workspace_id') != wid:
                raise CatalogError('JOB_CANCELLED', '任务已取消，未发布索引')
            if (snapshot('index', wid) != baseline or job.get('embedding_mode') != 'off'
                    or baseline.get('embedding_mode') != 'off'
                    or embedding_settings(self, wid)['revision'] != baseline['embedding_settings_revision']
                    or any(job.get(k) != baseline.get(k) for k in
                           ('embedding_settings_revision', 'wiki_signature', 'knowledge_signature', 'config_version'))):
                raise CatalogError('REVISION_CONFLICT', '索引、知识或配置已变化，未发布分块')
            old = dict(conn.execute(f"""SELECT id,json_extract(metadata,'$.length') FROM chunks
                       WHERE workspace_id=? AND generation=? AND source_id IN ({marks})""",
                       (wid, storage, *sources)))
            # FTS5's chunk_id is unindexed. Scan once, then delete by rowid.
            count = 0
            obsolete = []
            remaining = set(old)
            for rowid, key in conn.execute('SELECT rowid,chunk_id FROM chunk_fts WHERE workspace_id=?', (wid,)):
                count += 1
                if key in old:
                    remaining.discard(key)
                    obsolete.append((rowid,))
            expected = baseline['chunk_count']
            if (remaining or count != expected or len(obsolete) != len(old) or
                    conn.execute('SELECT count(*) FROM chunks WHERE workspace_id=? AND generation=?',
                                 (wid, storage)).fetchone()[0] != expected):
                raise CatalogError('REVISION_CONFLICT', '分块基线已变化，未发布索引')
            conn.executemany('DELETE FROM chunk_fts WHERE rowid=?', obsolete)
            conn.executemany('DELETE FROM chunks WHERE id=? AND workspace_id=?', ((key, wid) for key in old))
            conn.executemany('INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?)', (
                (c['id'], wid, storage, c['source_id'], c['content'], json.dumps(c['metadata'], ensure_ascii=False),
                 '', '[]') for c in chunks))
            conn.executemany('INSERT INTO chunk_fts(chunk_id,workspace_id,generation,content) VALUES(?,?,?,?)', prepared)
            total = round(baseline['avg_length'] * expected) - sum(old.values())
            total += sum(c['metadata']['length'] for c in chunks)
            count = expected - len(old) + len(chunks)
            index = dict(baseline, generation=job_id, chunk_generation=storage, workspace_file=workspace_file,
                         code_coverage=job['code_coverage'], chunk_count=count, avg_length=total / max(1, count),
                         updated_at=now(), revision=baseline['revision'] + 1)
            self._put(conn, 'index', index)
            job.update(status='succeeded', progress=100, finished_at=now(), revision=job['revision'] + 1)
            self._put(conn, 'job', job)

    def publish(self, workspace_id, job_id, chunks, workspace_file, config_version):
        # 在进入 SQLite 写事务前完成分词和 JSON 序列化，避免长持全局写锁阻塞其它操作。
        # SQLite 模式下按确定性 chunk_id 做增量同步（未变分块零分词、零 FTS5/chunks 重写）；
        # PostgreSQL 保留原路径。
        from memory_center.platform.retrieval import (
            has_chunk_fts,
            prepare_fts_rows,
            prepare_terms,
            tokens,
            write_delta_fts,
            write_prepared_terms,
        )
        use_fts5 = not self.db.url
        if use_fts5:
            existing_fts_ids = set()
            known_lengths = {}
            with self.db.connection() as ro_conn:
                if has_chunk_fts(ro_conn):
                    existing_fts_ids = {
                        row[0] for row in ro_conn.execute(
                            'SELECT chunk_id FROM chunk_fts WHERE workspace_id=?', (workspace_id,)
                        ).fetchall()
                    }
                for row in ro_conn.execute(
                    'SELECT id, metadata FROM chunks WHERE workspace_id=?', (workspace_id,)
                ).fetchall():
                    try:
                        meta = json.loads(row[1])
                        if isinstance(meta, dict) and 'length' in meta:
                            known_lengths[row[0]] = int(meta['length'])
                    except (TypeError, ValueError, json.JSONDecodeError):
                        continue
            prepared_fts = prepare_fts_rows(
                workspace_id, job_id, chunks,
                skip_ids=existing_fts_ids, known_lengths=known_lengths,
            )
            prepared_fts_map = {row[0]: row for row in prepared_fts}
            prepared_terms = []
        else:
            prepared_terms = prepare_terms(workspace_id, job_id, chunks)
            prepared_terms.sort(key=lambda row: (row[0], row[3]))
            prepared_fts = []
            prepared_fts_map = {}
        chunk_rows = [
            (chunk['id'], workspace_id, job_id, chunk['source_id'], chunk['content'],
             json.dumps(chunk['metadata'], ensure_ascii=False), chunk.get('profile', ''),
             json.dumps(chunk.get('embedding', [])))
            for chunk in chunks
        ]
        # Sort-Merge Bulk Load：按主键顺序排序后批量写入，将随机 B-Tree 页分裂转化为顺序追加。
        chunk_rows.sort(key=lambda row: row[0])
        new_chunk_ids = {row[0] for row in chunk_rows}
        vector_rows = (
            [(str(chunk['embedding']), chunk['id']) for chunk in chunks if chunk.get('embedding')]
            if self.db.url else []
        )
        avg_length = sum(c['metadata']['length'] for c in chunks) / max(1, len(chunks))
        with self.generation_lock(workspace_id), self.db.connection(True) as connection:
            previous_cache = None
            if not self.db.url:
                try:
                    previous_cache = connection.execute('PRAGMA cache_size').fetchone()[0]
                    connection.execute('PRAGMA cache_size=-262144')
                except Exception:
                    previous_cache = None
            try:
                row = connection.execute("SELECT payload FROM records WHERE kind='job' AND id=?", (job_id,)).fetchone()
                job = json.loads(row[0])
                if job['status'] != 'running':
                    raise CatalogError('JOB_CANCELLED', '任务已取消，未发布索引')
                if 'embedding_settings_revision' in job:
                    from memory_center.platform.project_embedding import embedding_settings
                    if embedding_settings(self, workspace_id)['revision'] != job['embedding_settings_revision']:
                        raise CatalogError('EMBEDDING_SETTINGS_CHANGED', '项目向量设置已改变，未发布索引，请重新提交任务')
                if use_fts5:
                    # 兜底处理写锁外快照到取锁之间被并发移除的 chunk_id。
                    if has_chunk_fts(connection):
                        live_fts_ids = {
                            r[0] for r in connection.execute(
                                'SELECT chunk_id FROM chunk_fts WHERE workspace_id=?', (workspace_id,)
                            ).fetchall()
                        }
                    else:
                        live_fts_ids = set()
                    missing_for_fts = [
                        c for c in chunks
                        if c['id'] not in live_fts_ids and c['id'] not in prepared_fts_map
                    ]
                    for chunk in missing_for_fts:
                        toks = tokens(chunk['content'])
                        row_fts = (chunk['id'], workspace_id, job_id, ' '.join(toks))
                        prepared_fts.append(row_fts)
                        prepared_fts_map[chunk['id']] = row_fts
                    write_delta_fts(connection, workspace_id, job_id, new_chunk_ids, prepared_fts)
                    # chunks 表增量更新：仅删改变动行，未变行只原地推进 generation。
                    existing_chunks = {
                        r[0]: (r[1], r[2], r[3], r[4])
                        for r in connection.execute(
                            'SELECT id, source_id, metadata, profile, embedding FROM chunks WHERE workspace_id=?',
                            (workspace_id,),
                        ).fetchall()
                    }
                    keep_ids = set()
                    to_insert_chunks = []
                    for crow in chunk_rows:
                        cid = crow[0]
                        prev = existing_chunks.get(cid)
                        if prev is not None and prev == (crow[3], crow[5], crow[6], crow[7]):
                            keep_ids.add(cid)
                        else:
                            to_insert_chunks.append(crow)
                    to_delete_ids = [(cid,) for cid in existing_chunks if cid not in keep_ids]
                    for offset in range(0, len(to_delete_ids), 5000):
                        connection.executemany(
                            'DELETE FROM chunks WHERE id=?',
                            to_delete_ids[offset:offset + 5000],
                        )
                    for offset in range(0, len(to_insert_chunks), 5000):
                        connection.executemany(
                            'INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?)',
                            to_insert_chunks[offset:offset + 5000],
                        )
                    if keep_ids:
                        connection.execute(
                            'UPDATE chunks SET generation=? WHERE workspace_id=? AND generation!=?',
                            (job_id, workspace_id, job_id),
                        )
                else:
                    write_prepared_terms(connection, workspace_id, prepared_terms)
                    # 确定性 chunk_id 在 PostgreSQL 下亦复用同一主键，插入前先清理旧代际避免 UniqueViolation。
                    connection.execute('DELETE FROM chunks WHERE workspace_id=? AND generation!=?', (workspace_id, job_id))
                    insert_sql = '''INSERT INTO chunks(id,workspace_id,generation,source_id,content,metadata,profile,embedding)
                                    VALUES(?,?,?,?,?,?,?,?)
                                    ON CONFLICT(id) DO UPDATE SET
                                      workspace_id=excluded.workspace_id,
                                      generation=excluded.generation,
                                      source_id=excluded.source_id,
                                      content=excluded.content,
                                      metadata=excluded.metadata,
                                      profile=excluded.profile,
                                      embedding=excluded.embedding'''
                    for offset in range(0, len(chunk_rows), 5000):
                        connection.executemany(insert_sql, chunk_rows[offset:offset + 5000])
                if vector_rows:
                    for offset in range(0, len(vector_rows), 5000):
                        connection.executemany('UPDATE chunks SET vector_value=?::vector WHERE id=?',
                                               vector_rows[offset:offset + 5000])
                if self.db.url:
                    from collections import Counter
                    profiles = Counter((c.get('profile'), len(c.get('embedding', []))) for c in chunks)
                    for (profile, dimension), _count in profiles.items():
                        if profile and 0 < dimension <= 2000:
                            name = 'mc_vec_' + profile + '_' + str(dimension)
                            connection.execute(f"CREATE INDEX IF NOT EXISTS {name} ON chunks USING hnsw ((vector_value::vector({dimension})) vector_cosine_ops) WHERE profile='{profile}'")
                index = {'id': workspace_id, 'workspace_id': workspace_id, 'generation': job_id,
                         'workspace_file': workspace_file, 'config_version': config_version, 'revision': 1,
                         'wiki_signature': job.get('wiki_signature', ''),
                         'knowledge_signature': job.get('knowledge_signature', ''),
                         'code_coverage': job.get('code_coverage', {}),
                         'embedding_profile': job.get('embedding_profile', next((c.get('profile', '') for c in chunks if c.get('profile')), '')),
                         'embedding_mode': job.get('embedding_mode', 'all' if any(c.get('profile') for c in chunks) else 'off'),
                         'embedding_settings_revision': job.get('embedding_settings_revision', 0),
                         'term_backend': 'fts5' if use_fts5 else 'chunk_terms',
                         'chunk_count': len(chunks), 'avg_length': avg_length, 'updated_at': now()}
                self._put(connection, 'index', index)
                job.update(status='succeeded', progress=100, finished_at=now(), revision=job['revision'] + 1)
                self._put(connection, 'job', job)
                if not use_fts5:
                    connection.execute('DELETE FROM chunks WHERE workspace_id=? AND generation!=?', (workspace_id, job_id))
            finally:
                if previous_cache is not None:
                    try:
                        connection.execute(f'PRAGMA cache_size={int(previous_cache)}')
                    except Exception:
                        try:
                            connection.execute('PRAGMA cache_size=-65536')
                        except Exception:
                            pass
