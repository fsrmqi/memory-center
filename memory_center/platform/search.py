"""Read-only, scope checked search across personal sources and explicit extensions."""

import base64
import json
import sqlite3

from memory_center.core.foundation.catalog import CatalogError
from memory_center.platform.personal import SEARCH_SOURCES, SPACE, _digest, require_personal


def _texts(service, actor, kind, query, cursor, limit):
    review = kind == "review"
    table, key = ("personal_reviews", "summary") if review else ("personal_todos", "title")

    def field(name):
        return f"(payload::jsonb->>'{name}')" if service.db.url else f"json_extract(payload,'$.{name}')"

    when = "created_at" if review else field("updated_at")
    pattern = query.lower().replace("!", "!!").replace("%", "!%").replace("_", "!_")
    where = f"space=? AND LOWER({field(key)}) LIKE ? ESCAPE '!'"
    args = [SPACE, "%" + pattern + "%"]
    if review:
        where += " AND restricted_to IN (?,?)"
        args.extend(["", actor.id])
    if cursor:
        if not isinstance(cursor, list) or len(cursor) != 2 or not all(isinstance(x, str) for x in cursor):
            raise CatalogError("PERSONAL_INVALID", "检索游标无效")
        where += f" AND ({when},id)<(?,?)"
        args.extend(cursor)
    with service.db.connection() as db:
        rows = db.execute(
            f"""SELECT payload,{when} FROM {table} WHERE {where}
                             ORDER BY {when} DESC,id DESC LIMIT ?""",
            (*args, limit + 1),
        ).fetchall()
    items = []
    for row in rows[:limit]:
        item = json.loads(row[0])
        if review:
            try:
                item = service.read_review(actor, item["id"])
            except CatalogError as exc:
                if exc.code == "RECORD_NOT_FOUND":
                    continue
                raise
            item["changed"] = any(s["changed"] for s in item["sources"])
        items.append(item)
    if len(rows) > limit:
        tail = rows[limit - 1]
        return items, [tail[1], json.loads(tail[0])["id"]]
    return items, ""


def _page(platform, actor, source, text, cursor, limit, workspace, skip_published):
    if source in ("todo", "review"):
        return _texts(platform.personal, actor, source, text, cursor, limit)
    if source == "record":
        page = platform.personal.search(actor, query=text, cursor=cursor, limit=limit)
    elif source == "personal_knowledge":
        page = platform.personal_candidates.list(actor, cursor, limit, query=text, reusable_only=True)
    elif source == "project":
        result = platform.lookup(actor, workspace, text, limit=limit)
        if result.get("state") in {"NOT_INDEXED", "STALE"}:
            raise CatalogError("INDEX_STALE", "项目索引不可用")
        return [
            dict(
                id=i["chunk_id"],
                content=i["content"],
                ref_id=result["ref_id"],
                freshness=i.get("freshness"),
                workspace_id=workspace,
                title=i["source"].get("path") or i["source"].get("title"),
                line=i["source"].get("line"),
            )
            for i in result.get("items", [])[:limit]
        ], ""
    else:
        result = platform.governance.call("assistant_knowledge", dict(action="search", query=text, limit=limit))
        return [
            dict(id=h["path"], title=h.get("title"), content=h.get("snippet"))
            for h in (result.get("hits") or result.get("doc_hits") or [])[:limit]
            if h.get("path") and not (skip_published and h.get("knowledge_status", {}).get("id"))
        ], ""
    return page["items"], page["next_cursor"]


def search(platform, actor, request, *, full_text=False):
    require_personal(actor)
    text = request.query.strip()
    allowed = [s for s in SEARCH_SOURCES if s in actor.search_sources]
    sources = request.sources or allowed
    if not sources or set(sources).intersection(SEARCH_SOURCES).difference(allowed):
        raise CatalogError("FORBIDDEN", "检索来源未获授权")
    workspace = request.workspace_id
    if not text or len(set(sources)) != len(sources) or bool(workspace) != ("project" in sources):
        raise CatalogError("PERSONAL_INVALID", "请输入关键词，项目来源与项目 ID 须同时指定")
    if "wiki" in sources and (actor.id != "admin" or "assistant_knowledge" not in actor.tools):
        raise CatalogError("FORBIDDEN", "无全局知识权限")
    if workspace:
        if "mc_lookup" not in actor.tools:
            raise CatalogError("FORBIDDEN", "无项目查询权限")
        platform.access.scope(actor, workspace)
    binding = _digest([actor.id, SPACE, text, sources, workspace])
    pending = dict.fromkeys(sources, "")
    if request.cursor:
        try:
            proof, pending = json.loads(base64.urlsafe_b64decode(request.cursor))
            if (
                proof != binding
                or not isinstance(pending, dict)
                or not pending
                or not set(pending) <= set(sources)
                or any(not isinstance(v, str) and k not in ("review", "todo") for k, v in pending.items())
            ):
                raise ValueError
        except (TypeError, ValueError, RecursionError):
            raise CatalogError("PERSONAL_INVALID", "检索游标与请求不匹配") from None
    items, states, more = [], {}, {}
    for source, cursor in pending.items():
        remaining = request.limit - len(items)
        if request.per_source:
            remaining = min(remaining, request.per_source)
        if not remaining:
            more[source] = cursor
            states[source] = "pending"
            continue
        try:
            rows, after = _page(
                platform, actor, source, text, cursor, remaining, workspace, "personal_knowledge" in sources
            )
        except (CatalogError, OSError, sqlite3.Error):
            states[source] = "unavailable"
            continue
        if after:
            more[source] = after
        states[source] = "top_k" if source in ("project", "wiki") else ("partial" if after else "complete")
        for row in rows:
            body = row.get("summary") or row.get("content") or row.get("title") or ""
            items.append(
                dict(
                    source_kind=source,
                    id=row["id"],
                    revision=row.get("revision"),
                    title=row.get("title") or body[:80],
                    excerpt=body if full_text else body[:320],
                    **{
                        k: row[k]
                        for k in (
                            "state",
                            "changed",
                            "freshness",
                            "ref_id",
                            "line",
                            "workspace_id",
                            "applicability",
                            "due_at",
                            "occurred_at",
                            "created_at",
                        )
                        if k in row
                    },
                )
            )
    complete = not request.cursor and all(v == "complete" for v in states.values())
    token = base64.urlsafe_b64encode(json.dumps([binding, more]).encode()).decode() if more else ""
    return dict(
        items=items,
        sources=states,
        next_cursor=token,
        coverage="complete" if complete else "partial",
        negative_claim_allowed=complete and not items,
    )
