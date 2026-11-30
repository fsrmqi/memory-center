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
            return self._public(self._load(db, actor, candidate_id))

    def list(self, actor, cursor, limit):
        require_personal(actor)
        where, args = 'space=? AND restricted_to IN (?,?)', [SPACE, '', actor.id]
        with self.db.connection() as db:
            if cursor:
                item = self._load(db, actor, cursor)
                where += ' AND (created_at<? OR (created_at=? AND id<?))'
                args.extend([item['created_at'], item['created_at'], cursor])
            rows = db.execute('SELECT payload FROM personal_candidates WHERE ' + where +
                              ' ORDER BY created_at DESC,id DESC LIMIT ?', (*args, limit + 1)).fetchall()
        items = [self._public(json.loads(row[0])) for row in rows[:limit]]
        return {'items': items, 'next_cursor': items[-1]['id'] if len(rows) > limit else ''}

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
            if item['state'] == 'published' and action == 'publish' and revision in {item['revision'], item['revision'] - 1}:
                return self._public(item)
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
                return dict(self._public(item), publication_preview=result, confirmation_token=token)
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
                item.update(state='published', revision=revision + 1, publication=receipt)
            item.pop('preview', None)
            self._update(db, item)
            return self._public(item)
