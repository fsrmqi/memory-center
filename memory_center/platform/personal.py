"""个人记录的持久化、修订和有界检索。"""
import base64
import hashlib
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from memory_center.core.foundation.catalog import CatalogError
from memory_center.platform.store import identity, now

PERSONAL_TOOLS = {'assistant_search', 'assistant_record', 'assistant_review', 'assistant_candidate', 'assistant_todo'}
SPACE = 'personal'
SEARCH_SOURCES = ('record', 'todo', 'review', 'personal_knowledge')


def require_personal(actor, write=False):
    if actor.personal not in ({'write'} if write else {'read', 'write'}):
        raise CatalogError('FORBIDDEN', '当前凭据无权访问个人空间或执行此操作')


def timestamp(value):
    try:
        moment = datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
        if moment.utcoffset() is None:
            raise ValueError
        return moment.astimezone(timezone.utc).isoformat(timespec='microseconds')
    except (ValueError, OverflowError):
        raise CatalogError('PERSONAL_INVALID', '时间必须包含有效的 UTC 偏移') from None


def period(start, end, zone):
    try:
        tz = ZoneInfo(zone)
        bounds = [datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
                  for value in (start, end)]
        normalized = []
        for bound in bounds:
            if bound.tzinfo is None:
                first, second = bound.replace(tzinfo=tz), bound.replace(tzinfo=tz, fold=1)
                if first.utcoffset() != second.utcoffset():
                    raise ValueError
                bound = first
            normalized.append(timestamp(bound.isoformat()))
        start, end = normalized
    except (ValueError, OverflowError, ZoneInfoNotFoundError):
        raise CatalogError('PERSONAL_INVALID', '时间范围或时区无效') from None
    if start >= end:
        raise CatalogError('PERSONAL_INVALID', '结束时间必须晚于开始时间')
    return start, end


def calendar_period(preset, zone):
    try:
        day = datetime.now(ZoneInfo(zone)).date()
    except (ValueError, ZoneInfoNotFoundError):
        raise CatalogError('PERSONAL_INVALID', '时区无效') from None
    if preset == 'week':
        day -= timedelta(days=day.weekday())
    return day.isoformat(), (day + timedelta(days=7 if preset == 'week' else 1)).isoformat()


def _digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(encoded.encode()).hexdigest()


class PersonalRecords:
    def __init__(self, database, access):
        self.db, self.access = database, access
        with database.connection(write=True) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS personal_records(
                id TEXT PRIMARY KEY, space TEXT NOT NULL, occurred_at TEXT NOT NULL,
                state TEXT NOT NULL, content TEXT NOT NULL, payload TEXT NOT NULL)''')
            db.execute('''CREATE INDEX IF NOT EXISTS personal_timeline
                ON personal_records(space,state,occurred_at,id)''')
            db.execute('''CREATE TABLE IF NOT EXISTS personal_requests(
                space TEXT NOT NULL, actor TEXT NOT NULL, request_key TEXT NOT NULL,
                fingerprint TEXT NOT NULL, result TEXT NOT NULL,
                PRIMARY KEY(space,actor,request_key))''')
            db.execute('''CREATE TABLE IF NOT EXISTS personal_reviews(
                id TEXT PRIMARY KEY, space TEXT NOT NULL, created_at TEXT NOT NULL,
                restricted_to TEXT NOT NULL, payload TEXT NOT NULL)''')
            db.execute('CREATE INDEX IF NOT EXISTS personal_review_timeline ON personal_reviews(space,created_at,id)')
            db.execute('''CREATE TABLE IF NOT EXISTS personal_project_links(
                record_id TEXT NOT NULL REFERENCES personal_records(id), workspace_id TEXT NOT NULL,
                owner TEXT NOT NULL, created_at TEXT NOT NULL, evidence_ref TEXT NOT NULL,
                PRIMARY KEY(record_id,workspace_id))''')
            db.execute('CREATE INDEX IF NOT EXISTS personal_links_project ON personal_project_links(workspace_id,record_id)')
            db.execute('''CREATE TABLE IF NOT EXISTS personal_todos(
                id TEXT PRIMARY KEY, space TEXT NOT NULL, state TEXT NOT NULL,
                sort_due TEXT NOT NULL, payload TEXT NOT NULL)''')
            db.execute('''CREATE INDEX IF NOT EXISTS personal_todo_order
                ON personal_todos(space,state,sort_due,id)''')
            db.execute('''CREATE TABLE IF NOT EXISTS personal_todo_requests(
                space TEXT NOT NULL, actor TEXT NOT NULL, request_key TEXT NOT NULL,
                fingerprint TEXT NOT NULL, result TEXT NOT NULL,
                PRIMARY KEY(space,actor,request_key))''')

    def create_todo(self, actor, title, due_at, source, idempotency_key, record_content=None):
        require_personal(actor, write=True)
        title = title.strip()
        if not title or len(title) > 160:
            raise CatalogError('PERSONAL_INVALID', '待办标题须为 1 至 160 个字符')
        due = timestamp(due_at) if due_at else ''
        key = (SPACE, actor.id, idempotency_key)
        if record_content is not None and source:
            raise CatalogError('PERSONAL_INVALID', '新增原话与引用已有记录只能选择一种')
        fields = self._text(record_content, [], '') if record_content is not None else None
        fingerprint = _digest([title, due, source] if fields is None else [title, due, source, fields])
        with self.db.connection(write=True) as db:
            if idempotency_key:
                saved = db.execute('''SELECT fingerprint,result FROM personal_todo_requests
                    WHERE space=? AND actor=? AND request_key=?''', key).fetchone()
                if saved:
                    if saved[0] != fingerprint:
                        raise CatalogError('IDEMPOTENCY_CONFLICT', '幂等键已用于另一条待办')
                    return json.loads(saved[1])
            created = timestamp(now())
            record = None
            if fields is not None:
                record = self._insert_record(db, actor, fields, '', created)
                source = {'id': record['id'], 'revision': record['revision']}
            elif source:
                record = self._record(db, source['id'])
                if record['revision'] != source['revision']:
                    raise CatalogError('REVISION_CONFLICT', '来源记录已更新，请重新读取')
            todo = dict(id=identity('todo'), title=title, due_at=due, source=source,
                        state='open', revision=1, created_at=created, updated_at=created, completed_at='')
            if record:
                todo['source_excerpt'] = record['content'].strip()[:240]
            payload = json.dumps(todo, ensure_ascii=False)
            db.execute('INSERT INTO personal_todos VALUES(?,?,?,?,?)',
                       (todo['id'], SPACE, todo['state'], '0' + due if due else '1', payload))
            if idempotency_key:
                db.execute('INSERT INTO personal_todo_requests VALUES(?,?,?,?,?)', (*key, fingerprint, payload))
        return todo

    def list_todos(self, actor, state, cursor, limit, include_source=False):
        require_personal(actor)
        with self.db.connection() as db:
            after = ('', '')
            if cursor:
                row = db.execute('SELECT sort_due,id FROM personal_todos WHERE space=? AND state=? AND id=?',
                                 (SPACE, state, cursor)).fetchone()
                if row is None:
                    raise CatalogError('PERSONAL_INVALID', '待办列表已变化，请重新加载')
                after = (row[0], row[1])
            rows = db.execute('''SELECT payload FROM personal_todos WHERE space=? AND state=?
                AND (sort_due,id)>(?,?) ORDER BY sort_due,id LIMIT ?''',
                              (SPACE, state, *after, limit + 1)).fetchall()
            items = [json.loads(row[0]) for row in rows[:limit]]
            if include_source:
                sources = {item['source']['id'] for item in items if item['source']}
                if sources:
                    placeholders = ','.join('?' for _ in sources)
                    records = db.execute(
                        f'SELECT id,payload FROM personal_records WHERE space=? AND id IN ({placeholders})',
                        (SPACE, *sources)).fetchall()
                    by_id = {row[0]: json.loads(row[1]) for row in records}
                    for item in items:
                        record = by_id.get(item['source']['id']) if item['source'] else None
                        if record:
                            item['source_changed'] = record['revision'] != item['source']['revision']
                            if 'source_excerpt' not in item:
                                item['source_excerpt'] = record['content'].strip()[:240]
        return {'items': items, 'next_cursor': items[-1]['id'] if len(rows) > limit else ''}

    @staticmethod
    def review_todo(db, ident):
        row = db.execute('SELECT payload FROM personal_todos WHERE space=? AND id=?',
                         (SPACE, ident)).fetchone()
        if not row:
            raise CatalogError('RECORD_NOT_FOUND', '待办来源不可访问')
        return json.loads(row[0])

    def review_todos(self, actor, start, end, zone, limit, cursors=None):
        require_personal(actor)
        first, last = period(start, end, zone)
        def field(key):
            return f"(payload::jsonb->>'{key}')" if self.db.url else f"json_extract(payload,'$.{key}')"
        created, completed = field('created_at'), field('completed_at')
        groups = {
            'open': ('sort_due', 'ASC', f'(sort_due<? OR ({created}>=? AND {created}<?))',
                     ('0' + last, first, last)),
            'done': (completed, 'DESC', f'{completed}>=? AND {completed}<?', (first, last)),
        }
        result = {'open': [], 'done': [], 'coverage': 'complete'}
        following = {}
        with self.db.connection() as db:
            if self.db.url:
                db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            for state, (order, direction, condition, bounds) in groups.items():
                if cursors and state not in cursors:
                    continue
                args = [SPACE, state, *bounds]
                if cursors:
                    ident, sep, proof = cursors[state].partition(':')
                    anchor = self.review_todo(db, ident)
                    expected = _digest([SPACE, actor.id, first, last, zone, state, ident, anchor['revision']])
                    if not sep or proof != expected or anchor['state'] != state:
                        raise CatalogError('PERSONAL_INVALID', '待办游标失效，请重新收集')
                    key = ('0' + anchor['due_at'] if anchor['due_at'] else '1') if state == 'open' else anchor['completed_at']
                    comparison = '>' if direction == 'ASC' else '<'
                    condition += f' AND ({order}{comparison}? OR ({order}=? AND id>?))'
                    args.extend([key, key, ident])
                rows = db.execute(f'''SELECT payload FROM personal_todos
                    WHERE space=? AND state=? AND {condition}
                    ORDER BY {order} {direction},id LIMIT ?''', (*args, limit + 1)).fetchall()
                result[state] = [json.loads(row[0]) for row in rows[:limit]]
                if len(rows) > limit:
                    tail = result[state][-1]
                    following[state] = tail['id'] + ':' + _digest(
                        [SPACE, actor.id, first, last, zone, state, tail['id'], tail['revision']])
        if following:
            result.update(coverage='partial', next_cursors=following)
        return result

    def change_todo(self, actor, action, todo_id, revision, due_at):
        require_personal(actor, write=True)
        due = timestamp(due_at) if action == 'reschedule' and due_at else ''
        with self.db.connection(write=True) as db:
            row = db.execute('SELECT payload FROM personal_todos WHERE space=? AND id=?',
                             (SPACE, todo_id)).fetchone()
            if not row:
                raise CatalogError('RECORD_NOT_FOUND', '待办不存在或不可访问')
            todo = json.loads(row[0])
            if todo['revision'] != revision:
                raise CatalogError('REVISION_CONFLICT', '待办已变化，请重新加载')
            updated = timestamp(now())
            if action == 'reschedule':
                if todo['state'] != 'open':
                    raise CatalogError('PERSONAL_INVALID', '重新打开待办后才能调整时间')
                if todo['due_at'] == due:
                    return todo
                todo['due_at'] = due
            else:
                state = 'done' if action == 'complete' else 'open'
                if todo['state'] == state:
                    return todo
                todo.update(state=state,
                            completed_at=updated if action == 'complete' else '')
            todo.update(revision=revision + 1, updated_at=updated)
            sort_due = '0' + todo['due_at'] if todo['due_at'] else '1'
            db.execute('UPDATE personal_todos SET state=?,sort_due=?,payload=? WHERE space=? AND id=?',
                       (todo['state'], sort_due, json.dumps(todo, ensure_ascii=False), SPACE, todo_id))
        return todo

    @staticmethod
    def _record(db, record_id):
        row = db.execute('SELECT payload FROM personal_records WHERE space=? AND id=?', (SPACE, record_id)).fetchone()
        if row is None:
            raise CatalogError('RECORD_NOT_FOUND', '记录不存在或不可访问')
        return json.loads(row[0])

    @staticmethod
    def _text(content, tags, source):
        normalized = list(dict.fromkeys(tag.strip() for tag in tags if tag.strip()))
        if not content.strip() or len(content) > 10000 or len(tags) > 20 or any(len(tag) > 80 for tag in normalized) or len(source) > 500:
            raise CatalogError('PERSONAL_INVALID', '正文、标签或来源超出限制')
        return dict(content=content, tags=normalized, source=source)

    @staticmethod
    def _insert_record(db, actor, fields, occurred, recorded):
        result = dict(fields, id=identity('personal'), personal_space_id=SPACE, author=actor.id,
                      occurred_at=occurred or recorded, recorded_at=recorded, updated_at=recorded,
                      revision=1, state='active')
        db.execute('INSERT INTO personal_records VALUES(?,?,?,?,?,?)',
                   (result['id'], SPACE, result['occurred_at'], result['state'], fields['content'],
                    json.dumps(result, ensure_ascii=False)))
        return result

    def capture(self, actor, content, tags, source, occurred_at, idempotency_key, event_source='', event_id=''):
        require_personal(actor, write=True)
        if len(idempotency_key) > 200:
            raise CatalogError('PERSONAL_INVALID', '幂等键超出限制')
        fields = self._text(content, tags, source)
        if bool(event_id.strip()) != bool(event_source.strip()):
            raise CatalogError('PERSONAL_INVALID', '原始事件需要同时指定来源系统和事件 ID')
        if event_id.strip():
            fields['origin'] = dict(source=event_source.strip(), id=event_id.strip())
        occurred = timestamp(occurred_at) if occurred_at else ''
        fingerprint = _digest([fields, occurred])
        key = (SPACE, actor.id, idempotency_key)
        with self.db.connection(write=True) as db:
            if idempotency_key:
                saved = db.execute('''SELECT fingerprint,result FROM personal_requests
                    WHERE space=? AND actor=? AND request_key=?''', key).fetchone()
                if saved:
                    if saved[0] != fingerprint:
                        raise CatalogError('IDEMPOTENCY_CONFLICT', '幂等键已用于另一条请求')
                    return json.loads(saved[1])
            result = self._insert_record(db, actor, fields, occurred, timestamp(now()))
            if idempotency_key:
                db.execute('INSERT INTO personal_requests VALUES(?,?,?,?,?)',
                           (*key, fingerprint, json.dumps(result, ensure_ascii=False)))
        return result

    def read(self, actor, record_id):
        require_personal(actor)
        with self.db.connection() as db:
            result = self._record(db, record_id)
            links = db.execute('SELECT workspace_id,created_at,owner,evidence_ref FROM personal_project_links WHERE record_id=? ORDER BY workspace_id',
                               (record_id,)).fetchall()
        result['projects'] = []
        for link in links:
            if link[0] not in actor.workspaces:
                continue
            try:
                workspace = self.access.catalog.get(link[0])
            except CatalogError:
                continue
            project = {'workspace_id': link[0], 'created_at': link[1], 'status': workspace['status']}
            if link[2] == actor.id and link[3]:
                project['evidence_ref'] = link[3]
            result['projects'].append(project)
        return result

    def mutate(self, actor, action, record_id, revision, content=None, tags=None, source=None, occurred_at='',
               workspace_id='', evidence_ref=''):
        require_personal(actor, write=True)
        if action in {'link', 'unlink'}:
            self.access.scope(actor, workspace_id, write=True)
        with self.db.connection(write=True) as db:
            record = self._record(db, record_id)
            if revision != record['revision']:
                raise CatalogError('REVISION_CONFLICT', '记录已变更，请读取最新修订')
            if action == 'update':
                record.update(self._text(record['content'] if content is None else content,
                                         record['tags'] if tags is None else tags,
                                         record['source'] if source is None else source))
                if occurred_at:
                    record['occurred_at'] = timestamp(occurred_at)
            elif action in {'archive', 'restore'}:
                state = 'archived' if action == 'archive' else 'active'
                if record['state'] == state:
                    return record
                record['state'] = state
            elif action == 'link':
                cursor = db.execute('''INSERT INTO personal_project_links VALUES(?,?,?,?,?)
                    ON CONFLICT(record_id,workspace_id) DO NOTHING''',
                                    (record_id, workspace_id, actor.id, now(), evidence_ref))
                if not cursor.rowcount:
                    return record
            elif action == 'unlink':
                cursor = db.execute('DELETE FROM personal_project_links WHERE record_id=? AND workspace_id=?',
                                    (record_id, workspace_id))
                if not cursor.rowcount:
                    return record
            else:
                raise CatalogError('PERSONAL_INVALID', '未知的个人记录操作')
            record.update(revision=revision + 1, updated_at=now())
            db.execute('''UPDATE personal_records SET occurred_at=?,state=?,content=?,payload=?
                        WHERE space=? AND id=?''', (record['occurred_at'], record['state'], record['content'],
                        json.dumps(record, ensure_ascii=False), SPACE, record_id))
        return record

    def search(self, actor, start='', end='', query='', cursor='', limit=20, state='active', workspace_id='', tag='',
               *, page=None):
        require_personal(actor)
        if workspace_id:
            self.access.scope(actor, workspace_id)
        if not 1 <= limit <= 100 or len(query) > 200 or len(tag) > 80 or len(cursor) > 512 or state not in {'active', 'archived'}:
            raise CatalogError('PERSONAL_INVALID', '查询参数超出范围')
        if page is not None and (page < 1 or cursor):
            raise CatalogError('PERSONAL_INVALID', '分页参数无效')
        start, end = timestamp(start) if start else '', timestamp(end) if end else ''
        if start and end and start >= end:
            raise CatalogError('PERSONAL_INVALID', '结束时间必须晚于开始时间')
        fingerprint = _digest([actor.id, start, end, query, state, workspace_id, tag])
        where, args = ['space=?', 'state=?'], [SPACE, state]
        if workspace_id:
            where.append('id IN (SELECT record_id FROM personal_project_links WHERE workspace_id=?)')
            args.append(workspace_id)
        for column, value in [('occurred_at>=?', start), ('occurred_at<?', end)]:
            if value:
                where.append(column)
                args.append(value)
        if tag:
            if self.db.url:
                where.append("EXISTS (SELECT 1 FROM jsonb_array_elements_text(payload::jsonb->'tags') AS t(value) WHERE value=?)")
            else:
                where.append("EXISTS (SELECT 1 FROM json_each(payload, '$.tags') WHERE value=?)")
            args.append(tag)
        if query.strip():
            escaped = query.strip().lower().replace('!', '!!').replace('%', '!%').replace('_', '!_')
            where.append("LOWER(content) LIKE ? ESCAPE '!'")
            args.append('%' + escaped + '%')
        if cursor:
            try:
                proof, when, ident = json.loads(base64.urlsafe_b64decode(cursor))
                if proof != fingerprint or not isinstance(when, str) or not isinstance(ident, str):
                    raise ValueError
            except (ValueError, TypeError):
                raise CatalogError('PERSONAL_INVALID', '游标与当前查询不匹配') from None
            where.append('(occurred_at<? OR (occurred_at=? AND id<?))')
            args.extend([when, when, ident])
        predicate = ' AND '.join(where)
        ordered = f'SELECT payload FROM personal_records WHERE {predicate} ORDER BY occurred_at DESC,id DESC LIMIT ?'
        with self.db.connection() as db:
            if page is not None:
                if self.db.url:
                    db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                total = db.execute(f'SELECT COUNT(*) FROM personal_records WHERE {predicate}', args).fetchone()[0]
                pages = max(1, (total + limit - 1) // limit)
                page = min(page, pages)
                rows = db.execute(ordered + ' OFFSET ?', (*args, limit, (page - 1) * limit)).fetchall()
                return dict(items=[json.loads(row[0]) for row in rows], total=total, page=page, pages=pages, page_size=limit)
            rows = db.execute(ordered, (*args, limit + 1)).fetchall()
        items = [json.loads(row[0]) for row in rows[:limit]]
        next_cursor = ''
        if len(rows) > limit:
            tail = items[-1]
            next_cursor = base64.urlsafe_b64encode(json.dumps([fingerprint, tail['occurred_at'], tail['id']]).encode()).decode()
        return dict(items=items, next_cursor=next_cursor)

    def _task(self, actor, task_id):
        task = self.access.owned(actor, 'session', task_id)
        if task['status'] != 'closed':
            raise CatalogError('PERSONAL_INVALID', '回顾仅接收已关闭的项目任务')
        return task

    def collect(self, actor, start, end, zone, cursor='', limit=20, task_ids=()):
        first, last = period(start, end, zone)
        result = self.search(actor, first, last, cursor=cursor, limit=limit)
        result['coverage'] = 'partial' if result['next_cursor'] or cursor else 'complete'
        tasks = []
        if not cursor:
            for task_id in dict.fromkeys(task_ids):
                task = self._task(actor, task_id)
                if first <= timestamp(task['closed_at']) < last:
                    tasks.append({key: task[key] for key in ('id', 'revision', 'workspace_id', 'outcome', 'closed_at')})
        result['project_tasks'] = tasks
        return dict(result, start=first, end=last, timezone=zone)

    def save_review(self, actor, start, end, zone, summary, sources):
        require_personal(actor, write=True)
        first, last = period(start, end, zone)
        if not summary.strip() or len(summary) > 16000 or not 1 <= len(sources) <= 100:
            raise CatalogError('PERSONAL_INVALID', '摘要或引用数量超出范围')
        if len({(item['kind'], item['id']) for item in sources}) != len(sources):
            raise CatalogError('PERSONAL_INVALID', '摘要引用不能重复')
        restricted = ''
        for source in sources:
            if source['kind'] == 'project_task':
                task = self._task(actor, source['id'])
                if task['revision'] != source['revision'] or not first <= timestamp(task['closed_at']) < last:
                    raise CatalogError('REVISION_CONFLICT', '项目任务已改变或超出时间范围')
                restricted = actor.id
        result = dict(id=identity('review'), start=first, end=last, timezone=zone, summary=summary,
                      sources=sources, revision=1, created_at=now(), author=actor.id)
        with self.db.connection(write=True) as db:
            for source in sources:
                if source['kind'] == 'todo':
                    todo = self.review_todo(db, source['id'])
                    if todo['state'] == 'done':
                        included = first <= todo['completed_at'] < last
                    else:
                        included = (first <= todo['created_at'] < last or
                                    bool(todo['due_at'] and todo['due_at'] < last))
                    if todo['revision'] != source['revision'] or not included:
                        raise CatalogError('REVISION_CONFLICT', '待办已改变或超出回顾范围')
                    source.update(state=todo['state'], completed_at=todo['completed_at'], due_at=todo['due_at'])
                    continue
                if source['kind'] != 'record':
                    continue
                record = self._record(db, source['id'])
                if record['revision'] != source['revision'] or record['state'] != 'active' or not first <= record['occurred_at'] < last:
                    raise CatalogError('REVISION_CONFLICT', '摘要来源已改变或超出时间范围')
            db.execute('INSERT INTO personal_reviews VALUES(?,?,?,?,?)',
                       (result['id'], SPACE, result['created_at'], restricted, json.dumps(result, ensure_ascii=False)))
        return result

    def read_review(self, actor, review_id):
        require_personal(actor)
        with self.db.connection() as db:
            row = db.execute('SELECT payload FROM personal_reviews WHERE space=? AND id=? AND restricted_to IN (?,?)',
                             (SPACE, review_id, '', actor.id)).fetchone()
            if row is None:
                raise CatalogError('RECORD_NOT_FOUND', '回顾不存在或不可访问')
            result = json.loads(row[0])
            for source in result['sources']:
                if source['kind'] == 'record':
                    record = self._record(db, source['id'])
                    source['changed'] = record['revision'] != source['revision']
                elif source['kind'] == 'todo':
                    todo = self.review_todo(db, source['id'])
                    source['changed'] = todo['revision'] != source['revision']
                elif source['kind'] != 'project_task':
                    raise CatalogError('PERSONAL_INVALID', '未知回顾来源')
        for source in result['sources']:
            if source['kind'] == 'project_task':
                try:
                    task = self._task(actor, source['id'])
                except CatalogError:
                    raise CatalogError('RECORD_NOT_FOUND', '回顾不存在或不可访问') from None
                source['changed'] = task['revision'] != source['revision']
        return result

    def list_reviews(self, actor, cursor, limit):
        require_personal(actor)
        where, args = 'space=? AND restricted_to IN (?,?)', [SPACE, '', actor.id]
        with self.db.connection() as db:
            if cursor:
                row = db.execute('SELECT created_at FROM personal_reviews WHERE ' + where + ' AND id=?',
                                 (*args, cursor)).fetchone()
                if row is None:
                    raise CatalogError('PERSONAL_INVALID', '回顾游标无效')
                where += ' AND (created_at<? OR (created_at=? AND id<?))'
                args.extend([row[0], row[0], cursor])
            rows = db.execute('SELECT payload FROM personal_reviews WHERE ' + where +
                              ' ORDER BY created_at DESC,id DESC LIMIT ?', (*args, limit + 1)).fetchall()
        summaries = []
        for row in rows[:limit]:
            review = json.loads(row[0])
            try:
                for source in review['sources']:
                    if source['kind'] == 'project_task':
                        self._task(actor, source['id'])
            except CatalogError:
                continue
            summaries.append({key: review[key] for key in ('id', 'start', 'end', 'timezone', 'author', 'created_at')})
        return {'items': summaries, 'next_cursor': json.loads(rows[limit - 1][0])['id'] if len(rows) > limit else ''}

    def export(self, actor):
        require_personal(actor)
        result = {'schema_version': 1, 'exported_at': now(), 'personal_space_id': SPACE}
        with self.db.connection() as db:
            if self.db.url:
                db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            records = db.execute('''SELECT payload FROM personal_records WHERE space=?
                ORDER BY occurred_at DESC,id DESC LIMIT 1001''', (SPACE,)).fetchall()
            reviews = db.execute('''SELECT payload FROM personal_reviews WHERE space=? AND restricted_to=''
                ORDER BY created_at DESC,id DESC LIMIT 1001''', (SPACE,)).fetchall()
            todos = db.execute('''SELECT payload FROM personal_todos WHERE space=?
                ORDER BY state,sort_due,id LIMIT 1001''', (SPACE,)).fetchall()
        if max(len(records), len(reviews), len(todos)) > 1000:
            raise CatalogError('EXPORT_LIMIT', '个人数据超过单次导出限制，请使用服务备份')
        result['records'] = [json.loads(row[0]) for row in records]
        result['reviews'] = [json.loads(row[0]) for row in reviews]
        result['todos'] = [json.loads(row[0]) for row in todos]
        return result
