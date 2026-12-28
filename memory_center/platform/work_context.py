"""Bounded observations, never evidence of authorship or permission to write."""
import json
import re
from pathlib import Path

from memory_center.core.foundation.catalog import CatalogError


def select_workspace(platform, actor, workspace_id, cwd):
    if workspace_id:
        platform.access.scope(actor, workspace_id, True)
        return workspace_id
    matches = []
    if cwd and not Path(cwd).is_absolute():
        raise CatalogError('WORKSPACE_REQUIRED', '请使用服务可见的绝对工作目录或指定项目')
    for wid in actor.workspaces:
        try:
            workspace = platform.access.scope(actor, wid, True)
        except CatalogError:
            continue
        root = Path(workspace['root']).resolve()
        if not cwd or Path(cwd).resolve().is_relative_to(root):
            matches.append(wid)
    if len(matches) != 1:
        raise CatalogError('WORKSPACE_REQUIRED', '无法唯一确定项目，请从 mc_workspaces 选择 workspace_id')
    return matches[0]


def snapshot(store, workspace):
    """Read only the registered root. Never follow arbitrary gitdir pointers."""
    root = Path(workspace['root'])
    head = root / '.git' / 'HEAD'
    branch = ''
    try:
        if not head.parent.is_symlink() and not head.is_symlink() and head.is_file():
            with head.open('rb') as stream:
                ref = stream.read(512).decode('utf8').strip()
            if ref.startswith('ref: refs/heads/') and not any(ch.isspace() for ch in ref[16:]):
                branch = ref[16:][:160]
            elif re.fullmatch('[a-f0-9]{40,64}', ref):
                branch = '@' + ref[:12]
    except (OSError, UnicodeError):
        pass
    indexes = store.list('index', workspace_id=workspace['workspace_id'], limit=1)
    return {'branch': branch, 'generation': indexes[0]['generation'] if indexes else '',
            'config_version': workspace['config_version']}


def changes(store, start, end):
    result = {'branch_changed': bool(start.get('branch') and end['branch'] and start['branch'] != end['branch']),
              'index_changed': start.get('generation') != end['generation']}
    if result['index_changed'] and end['generation']:
        try:
            job = store.get('job', end['generation'])
        except CatalogError:
            return result
        plan = job.get('incremental', {})
        result['latest_index_delta'] = {k: plan[k] for k in (
            'added_files', 'modified_files', 'deleted_files', 'sample_paths') if k in plan}
        result['single_generation'] = plan.get('baseline_generation') == start.get('generation')
    return result


def active_work(database, actor, workspace_id, exclude, topic, intent):
    status = "payload::jsonb->>'status'" if database.url else "json_extract(payload,'$.status')"
    with database.connection() as db:
        rows = db.execute(f"""SELECT payload FROM records WHERE kind='session' AND workspace_id=?
            AND owner=? AND id<>? AND {status}='active' ORDER BY updated_at DESC,id DESC LIMIT 21""",
            (workspace_id, actor.id, exclude)).fetchall()
    items = []
    for row in rows[:20]:
        other = json.loads(row[0])
        if (topic and topic == other.get('topic')) or (intent.strip() and intent.strip() == other['intent'].strip()):
            items.append(dict(session_id=other['id'], intent=other['intent'][:160],
                              next_step=other.get('next_step', '')[:240], updated_at=other['updated_at']))
    return {'possible_overlap': items[:3], 'overlap_truncated': len(rows) > 20 or len(items) > 3}
