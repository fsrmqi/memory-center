"""Derive evidence from live source revisions. Repetition never proves independence."""
import hashlib
import json
import re

from memory_center.core.foundation.catalog import CatalogError
from memory_center.platform.personal import SPACE
from memory_center.platform.store import now


def _records(db, ids, *, todos=False):
    table = 'personal_todos' if todos else 'personal_records'
    roots = {}
    for start in range(0, len(ids), 400):
        batch = ids[start:start + 400]
        placeholders = ','.join('?' for _ in batch)
        rows = db.execute(f'SELECT payload FROM {table} WHERE space=? AND id IN ({placeholders})',
                          (SPACE, *batch)).fetchall()
        for row in rows:
            record = json.loads(row[0])
            roots[record['id']] = record
    return roots


def evidence(personal, db, actor, item, *, detail=False):
    leaves, changed = [], False
    for source in item['sources']:
        if source['kind'] != 'review':
            leaves.append(source)
            continue
        row = db.execute("""SELECT payload FROM personal_reviews
            WHERE space=? AND id=? AND restricted_to IN (?,?)""", (SPACE, source['id'], '', actor.id)).fetchone()
        if row is None:
            raise CatalogError('RECORD_NOT_FOUND', '来源不可访问')
        review = json.loads(row[0])
        changed |= review['revision'] != source['revision']
        leaves.extend(review['sources'])
    todos = _records(db, list({s['id'] for s in leaves if s['kind'] == 'todo'}), todos=True)
    linked = {}
    for source in leaves:
        if source['kind'] == 'todo':
            todo = todos.get(source['id'])
            if todo is None:
                raise CatalogError('RECORD_NOT_FOUND', '待办来源不可访问')
            changed |= todo['revision'] != source['revision']
            if todo.get('source'):
                linked[source['id']] = todo['source']
        elif source['kind'] not in {'record', 'project_task'}:
            raise CatalogError('PERSONAL_INVALID', '未知证据来源')
    ids = {s['id'] for s in leaves if s['kind'] == 'record'}
    records = _records(db, list(ids | {s['id'] for s in linked.values()}))
    roots = {}
    for source in leaves:
        key = source['id']
        if source['kind'] == 'project_task':
            task = personal._task(actor, key)
            changed |= task['revision'] != source['revision']
            origin = ('task', key)
        else:
            if source['kind'] == 'todo' and key not in linked:
                roots.setdefault(('todo', key), set()).add(key)
                continue
            ref = linked[key] if source['kind'] == 'todo' else source
            record = records.get(ref['id'])
            if not record:
                raise CatalogError('RECORD_NOT_FOUND', '来源不可访问')
            changed |= record['state'] != 'active' or record['revision'] != ref['revision']
            event = record.get('origin')
            origin = ('event', event['source'], event['id']) if event else ('record', ref['id'])
        roots.setdefault(origin, set()).add(key)
    warnings = []
    if changed:
        warnings.append('来源已修订或归档，请重新核对。')
    if len(leaves) > len(roots):
        warnings.append('有重复来源或同一事件的转述，已合并计数。')
    if len(roots) <= 1 or re.search(r'所有|任何|一定|始终|全部|永远|\b(always|all versions|every)\b',
                                   item['content'] + ' ' + item['applicability'], re.I):
        warnings.append('请核对适用范围，单次观察不能证明普遍适用。')
    result = dict(citations=len(item['sources']), observations=len(leaves), root_count=len(roots),
                  event_count=sum(key[0] == 'event' for key in roots), independence='unknown',
                  changed=changed, warnings=warnings)
    if detail:
        result['roots'] = [dict(kind=k[0], origin=list(k[1:]), ids=sorted(ids)) for k, ids in roots.items()]
    return result


def published_file_matches(root, publication):
    path = root / publication['path']
    try:
        if (path.is_symlink() or not path.resolve().is_relative_to(root.resolve())
                or not path.is_file() or path.stat().st_size > 1_000_000):
            return False
        return hashlib.sha256(path.read_bytes()).hexdigest() == publication['content_sha256']
    except (OSError, RuntimeError):
        return False


def assess(service, db, actor, item, *, detail=False):
    result = service._public(item)
    report = evidence(service.personal, db, actor, item, detail=detail)
    result['evidence'] = report
    state = 'unpublished'
    if item['state'] == 'published':
        state = item.get('validity', 'current')
        if state == 'current' and (report['changed'] or not published_file_matches(service.root, item['publication'])):
            state = 'needs_review'
        if state == 'needs_review' and not report['changed']:
            report['warnings'].append('有反例或发布文件发生变化，请复核后再采用。')
    result.update(validity=state, reusable=state == 'current')
    return result


def feedback(service, actor, request):
    from memory_center.platform.personal import require_personal
    require_personal(actor, write=True)
    if request.action != 'feedback' and actor.id != 'admin':
        raise CatalogError('FORBIDDEN', '只有管理员可以裁定知识状态')
    with service.governance.lock, service.db.connection(write=True) as db:
        item = service._load(db, actor, request.candidate_id)
        if item['state'] != 'published' or item['revision'] != request.revision:
            raise CatalogError('REVISION_CONFLICT', '请重新读取已发布的最新修订')
        current = assess(service, db, actor, item)
        if current['validity'] in {'withdrawn', 'superseded'}:
            raise CatalogError('REVISION_CONFLICT', '该知识已撤回或被替代')
        action, note = request.action, request.note.strip()
        outcome = request.outcome if action == 'feedback' else action
        if not outcome or (outcome not in {'success', 'not_applicable'} and not note):
            raise CatalogError('PERSONAL_INVALID', '请选择复用结果，并为反例或裁定填写说明')
        if action == 'feedback':
            if outcome in {'failure', 'counterexample'}:
                item['validity'] = 'needs_review'
        elif action == 'withdraw':
            item['validity'] = 'withdrawn'
        elif action == 'supersede':
            other = service._load(db, actor, request.replacement_id)
            if (other['id'] == item['id'] or not assess(service, db, actor, other)['reusable']
                    or not _same_visibility(db, item['id'], other['id'])):
                raise CatalogError('PERSONAL_INVALID', '替代条目需已发布、有效且可见范围一致')
            item.update(validity='superseded', replacement_id=other['id'])
        elif action == 'reaffirm':
            if (current['evidence']['changed'] or not published_file_matches(service.root, item['publication'])):
                raise CatalogError('REVISION_CONFLICT', '来源或正文已变更，请重新生成候选并审阅')
            item['validity'] = 'current'
        else:
            raise CatalogError('PERSONAL_INVALID', '未知审核操作')
        item['revision'] += 1
        event = dict(actor=actor.id, outcome=outcome, note=note, at=now(), revision=item['revision'])
        db.execute('INSERT INTO personal_feedback VALUES(?,?,?)',
                   (item['id'], item['revision'], json.dumps(event, ensure_ascii=False)))
        item['last_feedback'] = event
        service._update(db, item)
        return assess(service, db, actor, item)


def _same_visibility(db, first, second):
    rows = db.execute('SELECT restricted_to FROM personal_candidates WHERE id IN (?,?)',
                      (first, second)).fetchall()
    return len(rows) == 2 and rows[0][0] == rows[1][0]
