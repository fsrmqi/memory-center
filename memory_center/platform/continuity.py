"""Bounded views over personal material and the current owner's project sessions."""

import json

from memory_center.core.foundation.catalog import CatalogError
from memory_center.core.foundation.continuation import content_boundary
from memory_center.platform.personal import SPACE, require_personal
from memory_center.platform.work_context import active_work, select_workspace, snapshot


def _related(platform, actor, source_ids):
    if (
        not source_ids
        or not actor.personal
        or not {"assistant_knowledge", "assistant_candidate"}.intersection(actor.tools)
    ):
        return [], False
    page = platform.personal_candidates.list(actor, "", 6, reusable_only=True, source_ids=source_ids)
    items = [
        dict(
            knowledge_id=k["id"],
            title=k["title"],
            revision=k["revision"],
            excerpt=k["content"][:400],
            applicability=k["applicability"][:240],
        )
        for k in page["items"]
    ]
    return items, bool(page["next_cursor"])


def personal_context(platform, actor, tag, workspace_id=""):
    require_personal(actor)
    tag = tag.strip()
    if not tag:
        raise CatalogError("PERSONAL_INVALID", "接续个人工作请指定标签")
    page = platform.personal.search(actor, tag=tag, workspace_id=workspace_id, limit=10)
    notes = [
        dict(
            id=r["id"],
            revision=r["revision"],
            excerpt=r["content"][:480],
            source=r["source"],
            occurred_at=r["occurred_at"],
        )
        for r in page["items"]
    ]
    ids = {r["id"]: r["revision"] for r in notes}
    todos = []
    more = bool(page["next_cursor"])
    if ids and "assistant_todo" in actor.tools:
        database = platform.personal.db
        source = "payload::jsonb->'source'->>'id'" if database.url else "json_extract(payload,'$.source.id')"
        marks = ",".join("?" for _ in ids)
        with database.connection() as db:
            rows = db.execute(
                f"""SELECT payload FROM personal_todos WHERE space=? AND {source} IN ({marks})
                                  ORDER BY CASE WHEN state='open' THEN 0 ELSE 1 END, sort_due,id LIMIT 11""",
                (SPACE, *ids),
            ).fetchall()
        more |= len(rows) > 10
        for row in rows[:10]:
            item = json.loads(row[0])
            ref = item["source"]
            todos.append(
                dict(
                    id=item["id"],
                    revision=item["revision"],
                    state=item["state"],
                    title=item["title"],
                    due_at=item.get("due_at"),
                    source=ref,
                    source_changed=ids[ref["id"]] != ref["revision"],
                )
            )
    knowledge, extra = _related(platform, actor, [*ids, *(t["id"] for t in todos)])
    return dict(
        tag=tag,
        records=notes,
        todos=todos,
        knowledge=knowledge,
        truncated=more or extra,
        content_boundary=content_boundary(data=["records", "todos", "knowledge"]),
    )


def project_context(platform, actor, workspace_id, topic, exclude="", intent=""):
    """Only explicit progress or outcomes from the same owner. Never transfer ownership."""
    if "mc_resume" not in actor.tools:
        return None
    workspace = platform.access.scope(actor, workspace_id)
    database = platform.store.db

    def field(key):
        return f"(payload::jsonb->>'{key}')" if database.url else f"json_extract(payload,'$.{key}')"

    with database.connection() as db:
        rows = db.execute(
            f"""SELECT payload FROM records
            WHERE kind='session' AND workspace_id=? AND owner=? AND id<>?
              AND COALESCE({field("topic")},'')=?
              AND (NULLIF({field("progress")},'') IS NOT NULL OR NULLIF({field("outcome")},'') IS NOT NULL OR NULLIF({field("follow_up")},'') IS NOT NULL)
            ORDER BY updated_at DESC,id DESC LIMIT 4""",
            (workspace_id, actor.id, exclude, topic),
        ).fetchall()
    recent = []
    for row in rows[:3]:
        s = json.loads(row[0])
        recent.append(
            dict(
                session_id=s["id"],
                revision=s["revision"],
                status=s["status"],
                intent=s["intent"][:240],
                summary=(s.get("outcome") or s.get("progress", ""))[:800],
                next_step=s.get("next_step", "") if s["status"] == "active" else s.get("follow_up", ""),
                observed_changes=s.get("observed_changes", {}),
                branch=(s.get("final_state") or s.get("initial_state") or {}).get("branch", ""),
                updated_at=s["updated_at"],
            )
        )
    closed = [s["session_id"] for s in recent if s["status"] == "closed"]
    knowledge, extra = _related(platform, actor, [exclude, *closed] if exclude else closed)
    state = snapshot(platform.store, workspace)
    return dict(topic=topic, sessions=recent, knowledge=knowledge, truncated=len(rows) > 3 or extra,
                current_state=state, next_steps=[s["next_step"] for s in recent if s["next_step"]],
                **active_work(database, actor, workspace_id, exclude, topic, intent))


def start_session(platform, actor, workspace_id, intent, topic, cwd=""):
    workspace_id = select_workspace(platform, actor, workspace_id, cwd)
    topic = topic.strip()
    if not topic and "mc_resume" in actor.tools and intent.strip().lower() in {
        "继续", "继续上次的工作", "继续未完成的任务", "continue", "resume"
    }:
        # Choose only an actual handoff, not a newer blank session.
        for prior in platform.store.list("session", workspace_id, actor.id, limit=20):
            if prior.get("outcome") or prior.get("progress") or prior.get("follow_up"):
                topic = prior.get("topic", "")
                break
    if len(topic) > 80:
        raise CatalogError("PERSONAL_INVALID", "主题最多 80 字")
    platform.access.scope(actor, workspace_id, True)
    context = project_context(platform, actor, workspace_id, topic, intent=intent)
    result = platform.access.start(actor, workspace_id, intent, topic)
    if context is not None:
        result["context"] = context
        result["content_boundary"] = content_boundary(data=["intent", "context"])
    return result


def checkpoint(platform, actor, session_id, progress, next_step, revision):
    if "mc_close" not in actor.tools:
        raise CatalogError("FORBIDDEN", "保存进度需要会话写权限")
    session = platform.access.owned(actor, "session", session_id)
    platform.access.scope(actor, session["workspace_id"], True)
    if session["status"] != "active":
        raise CatalogError("SESSION_CLOSED", "已关闭的会话不能修改")
    if not progress.strip() or revision < 1 or len(progress) > 2000 or len(next_step) > 500:
        raise CatalogError("PERSONAL_INVALID", "请提供当前修订、进度（最多 2000 字）和可选下一步（最多 500 字）")
    return platform.store.update(
        "session", session_id, dict(progress=progress.strip(), next_step=next_step.strip()), revision
    )
