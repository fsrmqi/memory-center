"""个人候选与受管 Wiki 的确认、写入和恢复回执。"""
import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path

from memory_center.core.foundation.catalog import CatalogError
from memory_center.platform.assistant import core
from memory_center.platform.personal import SPACE, require_personal
from memory_center.platform.personal_evidence import assess, evidence, published_file_matches
from memory_center.platform.store import identity, now


class PersonalCandidates:
    def __init__(self, personal, governance):
        self.personal, self.governance = personal, governance
        configured = os.environ.get('MEMORY_CENTER_PERSONAL_WIKI_WRITE_ROOT', '').strip()
        self.root = Path(configured).expanduser().resolve() if configured else governance.root
        self.db = personal.db
        with self.db.connection(write=True) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS personal_candidates(
                id TEXT PRIMARY KEY, space TEXT NOT NULL, created_at TEXT NOT NULL,
                restricted_to TEXT NOT NULL, payload TEXT NOT NULL)''')
            db.execute('CREATE INDEX IF NOT EXISTS personal_candidate_timeline ON personal_candidates(space,created_at,id)')
            db.execute("""CREATE TABLE IF NOT EXISTS personal_feedback(
                candidate_id TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(candidate_id,revision))""")
            self.preview_path_sql = ("(payload::jsonb->'preview'->'result'->>'path')" if self.db.url
                                     else "json_extract(payload,'$.preview.result.path')")
            db.execute(f'CREATE INDEX IF NOT EXISTS personal_preview_path ON personal_candidates({self.preview_path_sql})')
            self.path_sql = ("(payload::jsonb->'publication'->>'path')" if self.db.url
                             else "json_extract(payload,'$.publication.path')")
            db.execute(f'CREATE INDEX IF NOT EXISTS personal_candidate_path ON personal_candidates({self.path_sql})')

    @staticmethod
    def _load(db, actor, candidate_id):
        row = db.execute('SELECT payload FROM personal_candidates WHERE space=? AND id=? AND restricted_to IN (?,?)',
                         (SPACE, candidate_id, '', actor.id)).fetchone()
        if row is None:
            raise CatalogError('RECORD_NOT_FOUND', '候选不存在或不可访问')
        return json.loads(row[0])

    @staticmethod
    def _public(item):
        return {key: value for key, value in item.items() if key != 'preview'}

    @staticmethod
    def _update(db, item):
        db.execute('UPDATE personal_candidates SET payload=? WHERE space=? AND id=?',
                   (json.dumps(item, ensure_ascii=False), SPACE, item['id']))

    def _validate_sources(self, db, actor, sources):
        restricted = False
        for source in sources:
            if source['kind'] == 'record':
                record = self.personal._record(db, source['id'])
                valid = record['revision'] == source['revision'] and record['state'] == 'active'
            elif source['kind'] == 'todo':
                todo = self.personal.review_todo(db, source['id'])
                valid = todo['revision'] == source['revision']
                if todo.get('source'):
                    record = self.personal._record(db, todo['source']['id'])
                    valid &= record['revision'] == todo['source']['revision'] and record['state'] == 'active'
            elif source['kind'] == 'review':
                review = self.personal.read_review(actor, source['id'])
                restricted |= any(ref['kind'] == 'project_task' for ref in review['sources'])
                valid = review['revision'] == source['revision'] and not any(ref['changed'] for ref in review['sources'])
            else:
                task = self.personal._task(actor, source['id'])
                restricted = True
                valid = task['revision'] == source['revision']
            if not valid:
                raise CatalogError('REVISION_CONFLICT', '候选来源已修改、归档或失效')
        return restricted

    def create(self, actor, title, content, applicability, sources):
        require_personal(actor, write=True)
        title = title.strip()
        if not re.fullmatch(r'[\w\u3000-\u303f][\w\u3000-\u303f –—,.!?（）()]{0,159}', title):
            raise CatalogError('PERSONAL_INVALID', '标题请使用文字、空格和常用标点')
        if not content.strip() or len(content) > 16000 or not applicability.strip() or len(applicability) > 2000:
            raise CatalogError('PERSONAL_INVALID', '请填写结论和适用范围，并控制长度')
        if not 1 <= len(sources) <= 20 or len({item['id'] for item in sources}) != len(sources):
            raise CatalogError('PERSONAL_INVALID', '请选择 1–20 条不同的原始记录')
        item = dict(id=identity('candidate'), title=title, content=content, applicability=applicability, sources=sources,
                    author=actor.id, revision=1, state='pending', created_at=now())
        with self.db.connection(write=True) as db:
            restricted = self._validate_sources(db, actor, sources)
            if restricted and actor.id != 'admin':
                raise CatalogError('FORBIDDEN', '含项目来源的候选仅可由拥有该来源的管理员审阅')
            db.execute('INSERT INTO personal_candidates VALUES(?,?,?,?,?)',
                       (item['id'], SPACE, item['created_at'], actor.id if restricted else '', json.dumps(item, ensure_ascii=False)))
        return item

    def read(self, actor, candidate_id):
        require_personal(actor)
        with self.db.connection() as db:
            result = assess(self, db, actor, self._load(db, actor, candidate_id), detail=True)
            rows = db.execute("""SELECT payload FROM personal_feedback WHERE candidate_id=?
                ORDER BY revision DESC LIMIT 21""", (candidate_id,)).fetchall()
            result['feedback'] = [json.loads(row[0]) for row in rows[:20]]
            result['more_feedback'] = len(rows) > 20
            return result

    def list(self, actor, cursor, limit, *, query="", reusable_only=False, applicability="", source_ids=()):
        require_personal(actor)
        where, args = 'space=? AND restricted_to IN (?,?)', [SPACE, '', actor.id]

        def field(name):
            return f"(payload::jsonb->>'{name}')" if self.db.url else f"json_extract(payload,'$.{name}')"

        if source_ids:
            marks = ','.join('?' for _ in source_ids)
            def sources(table, alias):
                if self.db.url:
                    return f"jsonb_array_elements({table}.payload::jsonb->'sources') AS {alias}(value)"
                return f"json_each({table}.payload, '$.sources') AS {alias}"

            def key(alias):
                return f"{alias}.value->>'id'" if self.db.url else f"json_extract({alias}.value, '$.id')"

            # A review may itself cite the selected record, to-do or closed session.
            where += f""" AND EXISTS (SELECT 1 FROM {sources('personal_candidates', 'ref')}
                WHERE {key('ref')} IN ({marks}) OR EXISTS (
                    SELECT 1 FROM personal_reviews r, {sources('r', 'leaf')}
                    WHERE r.id={key('ref')} AND r.space=? AND r.restricted_to IN (?,?)
                    AND {key('leaf')} IN ({marks})))"""
            args.extend([*source_ids, SPACE, '', actor.id, *source_ids])
        if reusable_only:
            where += f" AND {field('state')}='published'"
        if applicability.strip():
            where += f" AND {field('applicability')}=?"
            args.append(applicability.strip())
        if query.strip():
            escaped = query.strip().lower().replace('!', '!!').replace('%', '!%').replace('_', '!_')
            columns = ('title', 'content', 'applicability')
            where += ' AND (' + ' OR '.join(f"LOWER({field(k)}) LIKE ? ESCAPE '!'" for k in columns) + ')'
            args.extend(['%' + escaped + '%'] * len(columns))
        with self.db.connection() as db:
            if cursor:
                item = self._load(db, actor, cursor)
                where += ' AND (created_at<? OR (created_at=? AND id<?))'
                args.extend([item['created_at'], item['created_at'], cursor])
            rows = db.execute('SELECT payload FROM personal_candidates WHERE ' + where +
                              ' ORDER BY created_at DESC,id DESC LIMIT ?', (*args, limit + 1)).fetchall()
            items = []
            for row in rows[:limit]:
                candidate = json.loads(row[0])
                try:
                    item = assess(self, db, actor, candidate)
                except CatalogError as exc:
                    if exc.code not in {'RECORD_NOT_FOUND', 'WORKSPACE_NOT_FOUND', 'WORKSPACE_PAUSED', 'FORBIDDEN'}:
                        raise
                    continue
                if not reusable_only or item['reusable']:
                    items.append(item)
        # A filtered page can be empty. Always advance by the last scanned row.
        return {'items': items, 'next_cursor': candidate['id'] if len(rows) > limit else ''}

    def _promote(self, item, confirm=False):
        try:
            return core.promote(self.root, item['title'],
                                item['content'] + '\n\n## 适用范围\n\n' + item['applicability'],
                                item['id'], source_refs=[f"{s['id']}@{s['revision']}" for s in item['sources']],
                                confirm=confirm)
        except core.WikiError as exc:
            raise CatalogError('GOVERNANCE_INVALID', str(exc)) from None

    def decide(self, actor, action, candidate_id, revision, token=''):
        require_personal(actor, write=True)
        if actor.id != 'admin':
            raise CatalogError('FORBIDDEN', '知识确认及发布要求管理员身份')
        with self.governance.lock, self.db.connection(write=True) as db:
            item = self._load(db, actor, candidate_id)
            published = item.get('published_revision', 2)
            if (item['state'] == 'published' and action == 'publish'
                    and revision in {item['revision'], published, published - 1}):
                return assess(self, db, actor, item)
            if item['revision'] != revision or item['state'] != 'pending':
                raise CatalogError('REVISION_CONFLICT', '候选已变更或完成审阅')
            if action == 'reject':
                item.update(state='rejected', revision=revision + 1)
            elif action == 'preview':
                self._validate_sources(db, actor, item['sources'])
                result = self._promote(item)
                token = secrets.token_urlsafe(32)
                item['preview'] = dict(token_hash=hashlib.sha256(token.encode()).hexdigest(), actor=actor.id,
                                       root_hash=hashlib.sha256(str(self.root.resolve()).encode()).hexdigest(),
                                       expires_at=int(time.time()) + 900, result=result)
                self._update(db, item)
                return dict(self._public(item), publication_preview=result, confirmation_token=token,
                            evidence=evidence(self.personal, db, actor, item, detail=True))
            elif action == 'publish':
                preview = item.get('preview', {})
                if (preview.get('token_hash') != hashlib.sha256(token.encode()).hexdigest()
                        or preview.get('actor') != actor.id):
                    raise CatalogError('PREVIEW_REQUIRED', '请先预览并确认当前候选')
                if preview['root_hash'] != hashlib.sha256(str(self.root.resolve()).encode()).hexdigest():
                    raise CatalogError('PREVIEW_EXPIRED', '发布目标已改变，请重新预览')
                expected = preview['result']
                target = self.root / expected['path']
                if (target.is_file() and not target.is_symlink() and target.resolve().is_relative_to(self.root.resolve())
                        and hashlib.sha256(target.read_bytes()).hexdigest() == expected['content_sha256']):
                    receipt = dict(expected, confirmed=True, status='已晋升')
                else:
                    if preview['expires_at'] < time.time():
                        raise CatalogError('PREVIEW_EXPIRED', '预览已过期，请重新预览')
                    self._validate_sources(db, actor, item['sources'])
                    if self._promote(item) != expected:
                        raise CatalogError('PREVIEW_EXPIRED', '发布目标或内容已改变，请重新预览')
                    receipt = self._promote(item, confirm=True)
                item.update(state='published', revision=revision + 1, published_revision=revision + 1, publication=receipt)
            item.pop('preview', None)
            self._update(db, item)
            result = assess(self, db, actor, item) if action == 'publish' else self._public(item)
        if action == 'publish':
            status = self.governance.refresh_publication(self.root)
            if status != 'ready':
                result['index_status'] = status
        return result

    def check_publications(self, actor, result):
        """Overlay live status on managed Wiki results, including pre-upgrade publications."""
        with self.db.connection() as db:
            def usable(hit):
                path = hit.get('path')
                if not path:
                    return True
                row = db.execute(f"""SELECT payload FROM personal_candidates
                    WHERE space=? AND {self.path_sql}=? ORDER BY created_at DESC LIMIT 1""",
                                 (SPACE, path)).fetchone()
                if not row:
                    # A process may have stopped after writing a file but before committing its receipt.
                    if self.root.resolve() == self.governance.root.resolve():
                        pending = db.execute(f"""SELECT payload FROM personal_candidates
                            WHERE space=? AND {self.preview_path_sql}=?""", (SPACE, path)).fetchall()
                        for entry in pending:
                            preview = json.loads(entry[0])['preview']
                            if (preview['root_hash'] == hashlib.sha256(str(self.root.resolve()).encode()).hexdigest()
                                    and published_file_matches(self.root, preview['result'])):
                                return False
                    return True
                candidate = json.loads(row[0])
                try:
                    state = assess(self, db, actor, candidate)
                    if self.root.resolve() != self.governance.root.resolve():
                        state.update(validity='needs_review', reusable=False)
                except CatalogError:
                    return False
                hit['knowledge_status'] = {key: state[key] for key in ('id', 'revision', 'validity', 'reusable')}
                return state['reusable']

            if 'path' in result and not usable(result):
                if 'knowledge_status' not in result:
                    raise CatalogError('RECORD_NOT_FOUND', '来源不可访问')
                result.update(content='', next_start_line=None, truncated=False,
                              warning='该版本需复核、已撤回或被替代，已省略正文。请检查候选的当前状态。')
            excluded = 0
            for key in ('hits', 'doc_hits', 'dir_hits'):
                if key in result:
                    hits = result[key]
                    result[key] = [hit for hit in hits if usable(hit)]
                    removed = len(hits) - len(result[key])
                    excluded += removed
                    if removed:
                        result['total_' + key] = len(result[key])
            for group, hits in result.get('context', {}).items():
                kept = [hit for hit in hits if usable(hit)]
                result['context'][group] = kept
                excluded += len(hits) - len(kept)
            if 'context' in result:
                result['source_count'] = sum(map(len, result['context'].values()))
            if excluded:
                result.update(excluded_unavailable=excluded, negative_claim_allowed=False)
