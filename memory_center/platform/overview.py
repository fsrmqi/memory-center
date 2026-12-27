"""Compact admin-only world summary. Never load full project lists or trace bodies."""

import json
from collections import defaultdict

from memory_center.platform.wiki_sources import WikiSources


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
        traces = [dict(tool=row[0], workspace_id=row[1]) for row in db.execute(
            'SELECT tool,workspace_id FROM mcp_calls ORDER BY started_at DESC,id DESC LIMIT 15'
        ).fetchall()]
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
            for row in rows:
                key, item = row[0], json.loads(row[1])
                projects[key]['letters'].append({k: item.get(k) for k in ('id', 'title', 'content', 'revision')})
    return dict(projects=projects, jobs=sorted(set(jobs)), traces=traces)
