"""Compact admin-only world summary. Never load full project lists or trace bodies."""

import json
import math
from collections import defaultdict

from memory_center.platform.wiki_sources import WikiSources

_CONFLICT_CUES = ('冲突', '矛盾', '过期', '失效', '替换', '变更', 'conflict', 'stale', 'deprecated', 'breaking')
_HIGH_SIGNAL_CUES = ('决策', '规范', '规则', '根因', '故障', '踩坑', '注意', '必须', '禁止', 'decision', 'rule', 'root cause', 'incident')


def letter_priority(item: dict) -> int:
    """Rank pending memory letters so conflicts and high-signal decisions surface first."""
    text = f"{item.get('title') or ''} {item.get('content') or ''}".lower()
    score = 0
    if item.get('review_reason'):
        score += 40
    if any(cue in text for cue in _CONFLICT_CUES):
        score += 30
    if any(cue in text for cue in _HIGH_SIGNAL_CUES):
        score += 20
    if item.get('refs') or item.get('evidence'):
        score += 10
    return score


def overview_data(service, workspace_ids):
    allowed = service.catalog.workspace_versions(active_only=True)
    projects = {key: dict(wikiCount=0, memoryCount=0, pendingCount=0, letters=[])
                for key in workspace_ids if key in allowed}
    store = service.store
    links = defaultdict(set)
    if projects:
        for source in WikiSources(store).sources():
            if source['status'] == 'active':
                targets = projects.keys() & set(source['workspace_ids'])
                if targets:
                    links[source['id']].update(targets)
    status = "(payload::jsonb->>'status')" if store.db.url else "json_extract(payload,'$.status')"
    jobs = []
    with store.db.connection() as db:
        if store.db.url:
            db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        traces = [
            dict(tool=row[0], workspace_id=row[1], client=row[2], status=row[3], started_at=row[4])
            for row in db.execute(
                'SELECT tool,workspace_id,client,status,started_at FROM mcp_calls ORDER BY started_at DESC,id DESC LIMIT 15'
            ).fetchall()
        ]
        ids = list(projects.keys() | links.keys())
        for start in range(0, len(ids), 500):
            batch = ids[start:start + 500]
            scope = "workspace_id IN (" + ",".join("?" for _ in batch) + ")"
            rows = db.execute(f"""
                SELECT workspace_id,kind,{status},COUNT(*) FROM records
                WHERE {scope} AND kind IN ('wiki','memory','job')
                GROUP BY workspace_id,kind,{status}""", batch).fetchall()
            for row in rows:
                key, kind, state, count = row[0], row[1], row[2], row[3]
                if kind == 'wiki' and state == 'active':
                    for target in links.get(key, ()):
                        projects[target]['wikiCount'] += count
                if key not in projects:
                    continue
                if kind == 'wiki' and state != 'deleted':
                    projects[key]['wikiCount'] += count
                elif kind == 'job' and state in ('running', 'queued'):
                    jobs.append(key)
                elif kind == 'memory' and state in ('confirmed', 'pending'):
                    projects[key]['memoryCount' if state == 'confirmed' else 'pendingCount'] += count
        pending = [key for key, item in projects.items() if item['pendingCount']]
        if pending:
            params = ','.join('?' for _ in pending)
            rows = db.execute(f"""
                SELECT r.workspace_id,r.payload FROM records r JOIN (
                    SELECT id,ROW_NUMBER() OVER (
                        PARTITION BY workspace_id ORDER BY updated_at DESC,id DESC
                    ) AS pos FROM records WHERE kind='memory' AND {status}='pending'
                    AND workspace_id IN ({params})
                ) ranked ON r.id=ranked.id WHERE ranked.pos<=5 ORDER BY ranked.pos""", pending).fetchall()
            scored = []
            for row in rows:
                key, item = row[0], json.loads(row[1])
                entry = {k: item.get(k) for k in ('id', 'title', 'content', 'revision')}
                scored.append((key, letter_priority(item), entry))
            for key in pending:
                items_for_key = [item for item in scored if item[0] == key]
                items_for_key.sort(key=lambda pair: -pair[1])
                projects[key]['letters'].extend(pair[2] for pair in items_for_key)
    return dict(projects=projects, jobs=sorted(set(jobs)), traces=traces)


def list_sessions(service, *, workspace_id='', status='', page=1, page_size=20):
    """Read-only admin view of MCP delivery sessions (mc_start / mc_resume / mc_close)."""
    store = service.store
    status_expr = "(payload::jsonb->>'status')" if store.db.url else "json_extract(payload,'$.status')"
    where = "kind='session'"
    args = []
    if workspace_id:
        where += ' AND workspace_id=?'
        args.append(workspace_id)
    if status:
        where += f' AND {status_expr}=?'
        args.append(status)
    with store.db.connection() as db:
        if store.db.url:
            db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        total = db.execute(f'SELECT COUNT(*) FROM records WHERE {where}', args).fetchone()[0]
        pages = max(1, math.ceil(total / page_size))
        page = min(max(1, page), pages)
        rows = db.execute(
            f'SELECT payload FROM records WHERE {where} ORDER BY updated_at DESC,id DESC LIMIT ? OFFSET ?',
            (*args, page_size, (page - 1) * page_size),
        ).fetchall()
    items = []
    for row in rows:
        s = json.loads(row[0])
        state_snap = s.get('final_state') or s.get('initial_state') or {}
        items.append(dict(
            id=s.get('id', ''),
            workspace_id=s.get('workspace_id', ''),
            owner=s.get('owner', ''),
            status=s.get('status', 'active'),
            revision=s.get('revision', 1),
            topic=(s.get('topic') or '')[:80],
            intent=(s.get('intent') or '')[:400],
            progress=(s.get('progress') or '')[:800],
            next_step=(s.get('next_step') or '')[:500],
            outcome=(s.get('outcome') or '')[:1000],
            follow_up=(s.get('follow_up') or '')[:500],
            branch=(state_snap.get('branch') or '')[:120] if isinstance(state_snap, dict) else '',
            observed_changes=s.get('observed_changes') if isinstance(s.get('observed_changes'), dict) else {},
            created_at=s.get('created_at', ''),
            updated_at=s.get('updated_at', ''),
            closed_at=s.get('closed_at', ''),
        ))
    return dict(items=items, page=page, page_size=page_size, pages=pages, total=total)
