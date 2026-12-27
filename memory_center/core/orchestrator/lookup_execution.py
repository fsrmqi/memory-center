"""Hybrid retrieval execution isolated from lookup orchestration."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from memory_center.core.storage.runtime import RuntimeStore
from memory_center.core.storage.workspace import WorkspaceStore


def execute_hybrid_retrieval(
    store: WorkspaceStore,
    workspace_file: str | Path,
    query: str,
    *,
    config: Any,
    node_types: list[str] | None,
    limit: int,
    freshness: dict[str, Any],
    learned_weights: dict[str, Any],
    effective_project: str,
) -> tuple[dict[str, Any], bool, bool]:
    """Run the bounded retrieval against a project shard or global graph."""
    from ..retrieval.hybrid import hybrid_retrieve

    graph_path = store.graph_db_path
    shard_graph_used = False
    shard_available = True
    unified_project_filter = ""
    if effective_project:
        try:
            from ..indexing.control_plane import index_control_status
            from ..indexing.shards import service_shard_graph_path, unified_graph_mode_enabled

            generation = str(index_control_status(store).get("active_generation", "") or "")
            shard_path = service_shard_graph_path(store, generation, effective_project) if generation else None
            if shard_path:
                graph_path = shard_path
                shard_graph_used = True
            elif unified_graph_mode_enabled(store) and store.graph_db_path.is_file():
                # 统一图模式：不再物化 133 份 *.graph.db 副本，直接查主图并按项目严格隔离。
                graph_path = store.graph_db_path
                unified_project_filter = effective_project
            else:
                # 后台定向刷新与查询并发时，active_generation 可能已写入而 shard
                # 文件尚未落盘（发布中间态）。短退避后重读一次 generation 与
                # shard 路径，跨过中间态；仍缺失才视为 shard 未发布。
                import time as _time

                _time.sleep(0.05)
                generation = str(index_control_status(store).get("active_generation", "") or "")
                shard_path = service_shard_graph_path(store, generation, effective_project) if generation else None
                if shard_path:
                    graph_path = shard_path
                    shard_graph_used = True
                else:
                    shard_available = False
        except Exception:
            shard_available = False
    if not shard_available:
        return ({
            "results": [], "total_found": 0, "returned": 0,
            "retrieval_summary": {"total": 0, "reason": "service_shard_not_published"},
            "progressive": {"summary": [], "details": [], "evidence": []},
            "index_scope_unavailable": True, "index_source": "service_shard_unavailable",
        }, shard_graph_used, shard_available)
    with RuntimeStore(graph_path) as graph:
        retrieve_limit = max(limit, 50) if unified_project_filter else limit
        result = hybrid_retrieve(
            graph=graph, workspace_file=str(workspace_file), query=query, config=config,
            node_types=node_types, limit=retrieve_limit, freshness=freshness, learned_weights=learned_weights,
        )
    if unified_project_filter:
        scoped = [
            row for row in (result.get("results") or [])
            if str((row.get("node") or row).get("project", "") or "") == unified_project_filter
        ][:limit]
        result["results"] = scoped
        result["total_found"] = len(scoped)
        result["returned"] = len(scoped)
        result["retrieval_summary"] = {
            **(result.get("retrieval_summary") or {}),
            "total": len(scoped),
            "project_scope": unified_project_filter,
        }
        # 严格过滤 progressive，避免泄漏兄弟服务节点与证据。
        prog = result.get("progressive")
        if isinstance(prog, dict):
            result["progressive"] = {
                key: [
                    item for item in items
                    if not isinstance(item, dict)
                    or not item.get("project")
                    or str(item.get("project", "")) == unified_project_filter
                ][:limit]
                if isinstance(items, list) else items
                for key, items in prog.items()
            }
        result["index_source"] = "unified_graph_project_scoped"
    else:
        result["index_source"] = "service_graph_shard" if shard_graph_used else "global_graph"
    return result, shard_graph_used, shard_available


__all__ = ["execute_hybrid_retrieval"]
