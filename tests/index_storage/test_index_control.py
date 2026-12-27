import json
from pathlib import Path

from memory_center.core.indexing.control_plane import index_control_status
from memory_center.core.indexing.reindex import _affected_shard_projects, _graph_scope_path_filters, reindex_workspace
from memory_center.core.indexing.shards import load_service_shard, service_shard_graph_path
from memory_center.core.orchestrator.query import memory_query_hybrid, memory_search_code
from memory_center.core.retrieval.cross_service import (
    evaluate_cross_shard_replay,
    query_cross_service_shards,
    route_cross_service_shards,
)
from memory_center.core.retrieval.cross_service_fusion import evaluate_cross_shard_fusion, fuse_cross_shard_result
from memory_center.core.storage.runtime import RuntimeStore
from memory_center.core.storage.workspace import WorkspaceStore
from memory_center.core.workspace.config import load_workspace_config


def test_reindex_publishes_active_generation_and_shard_manifest(tmp_path: Path) -> None:
    from tests.fixtures import copy_demo_workspace

    workspace = copy_demo_workspace(tmp_path)
    store = WorkspaceStore(workspace)
    reindex_workspace(load_workspace_config(workspace), store, parallel=False)

    control = index_control_status(store)
    manifest = store.read_json_prefer_backend("shard-manifest.json", {})
    assert control["status"] == "ready"
    assert control["active_generation"]
    assert manifest["generation"] == control["active_generation"]
    assert manifest["service_shards"]
    project = next(iter(manifest["service_shards"]))
    shard = load_service_shard(store, control["active_generation"], project)
    assert shard and shard["files"]
    assert service_shard_graph_path(store, control["active_generation"], project)


def test_project_queries_prefer_physical_service_shards(tmp_path: Path) -> None:
    from tests.fixtures import copy_demo_workspace

    workspace = copy_demo_workspace(tmp_path)
    store = WorkspaceStore(workspace)
    reindex_workspace(load_workspace_config(workspace), store, parallel=False)
    project = next(iter(store.read_json_prefer_backend("shard-manifest.json", {})["service_shards"]))

    code = memory_search_code(workspace, "article", project=project)
    query = memory_query_hybrid(workspace, "article", project=project)

    assert code["index_source"] == "service_shard"
    assert query["index_source"] == "service_graph_shard"


def test_partial_reindex_uses_copy_on_write_service_shards(tmp_path: Path, monkeypatch) -> None:
    from tests.fixtures import copy_demo_workspace

    workspace = copy_demo_workspace(tmp_path)
    store = WorkspaceStore(workspace)
    reindex_workspace(load_workspace_config(workspace), store, parallel=False)
    first_generation = index_control_status(store)["active_generation"]
    project = next(iter(store.read_json_prefer_backend("shard-manifest.json", {})["service_shards"]))

    def forbidden_python_materialization(*_args, **_kwargs):
        raise AssertionError("partial generation export must stay inside SQLite")

    monkeypatch.setattr(RuntimeStore, "project_subgraph", forbidden_python_materialization)
    reindex_workspace(load_workspace_config(workspace), store, projects=[project], parallel=False)
    generation = index_control_status(store)["active_generation"]
    manifest_path = store.index_dir / "generations" / generation / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert manifest["copy_on_write"] is True
    assert manifest["rebuilt_services"] == [project]
    assert manifest["graph_export_mode"] == "sqlite_attach_select"
    assert manifest["timing_ms"]["graph_shards"] >= 0
    rebuilt = service_shard_graph_path(store, generation, project)
    previous_rebuilt = service_shard_graph_path(store, first_generation, project)
    assert rebuilt and previous_rebuilt
    assert rebuilt.stat().st_ino != previous_rebuilt.stat().st_ino
    unchanged = next(name for name in manifest["services"] if name != project)
    current_unchanged = service_shard_graph_path(store, generation, unchanged)
    previous_unchanged = service_shard_graph_path(store, first_generation, unchanged)
    assert current_unchanged and previous_unchanged
    assert current_unchanged.stat().st_ino == previous_unchanged.stat().st_ino


def test_partial_multi_project_export_is_parallel_and_lossless(tmp_path: Path) -> None:
    from tests.fixtures import copy_demo_workspace

    workspace = copy_demo_workspace(tmp_path)
    store = WorkspaceStore(workspace)
    config = load_workspace_config(workspace)
    reindex_workspace(config, store, parallel=False)
    projects = sorted(store.read_json_prefer_backend("shard-manifest.json", {})["service_shards"])[:2]

    reindex_workspace(config, store, projects=projects, parallel=False)

    generation = index_control_status(store)["active_generation"]
    manifest = json.loads(
        (store.index_dir / "generations" / generation / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["rebuilt_services"] == projects
    assert manifest["graph_export_workers"] == 2
    with RuntimeStore(store.graph_db_path) as global_graph:
        global_conn = global_graph.connect()
        for project in projects:
            shard_path = service_shard_graph_path(store, generation, project)
            assert shard_path
            expected_nodes = global_conn.execute(
                "SELECT COUNT(*) FROM nodes WHERE project=?", (project,)
            ).fetchone()[0]
            expected_edges = global_conn.execute(
                """
                SELECT COUNT(*)
                FROM edges AS edge
                JOIN nodes AS source_node ON source_node.id=edge.source_id
                JOIN nodes AS target_node ON target_node.id=edge.target_id
                WHERE source_node.project=? AND target_node.project=?
                """,
                (project, project),
            ).fetchone()[0]
            with RuntimeStore(shard_path) as shard:
                counts = shard.counts()
                plan = shard.connect().execute(
                    "EXPLAIN QUERY PLAN SELECT id FROM nodes WHERE project=?", (project,)
                ).fetchall()
            assert counts["nodes"] == expected_nodes
            assert counts["edges"] == expected_edges
            assert any("idx_nodes_project" in str(row[3]) for row in plan)


def test_reindex_automatically_keeps_only_active_and_previous_generations(tmp_path: Path) -> None:
    from tests.fixtures import copy_demo_workspace

    workspace = copy_demo_workspace(tmp_path)
    store = WorkspaceStore(workspace)
    config = load_workspace_config(workspace)
    for _ in range(3):
        reindex_workspace(config, store, parallel=False)

    control = index_control_status(store)
    generations = sorted(path.name for path in (store.index_dir / "generations").iterdir() if path.is_dir())
    assert len(generations) == 2
    assert control["active_generation"] in generations
    assert control["previous_generation"] in generations


def test_absolute_path_filter_rebuilds_only_its_service_shard() -> None:
    file_index = [
        {
            "project": "order-service",
            "path": "src/main/java/OrderController.java",
            "abs_path": "/work/order/src/main/java/OrderController.java",
        },
        {
            "project": "user-service",
            "path": "src/main/java/UserController.java",
            "abs_path": "/work/user/src/main/java/UserController.java",
        },
    ]

    assert _affected_shard_projects(
        file_index,
        set(),
        ["/work/order/src/main/java/OrderController.java"],
    ) == {"order-service"}
    assert _graph_scope_path_filters(
        file_index,
        ["/work/order/src/main/java/OrderController.java"],
    ) == ["src/main/java/OrderController.java"]


def test_graph_store_indexes_file_path_for_targeted_refresh(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / ".memory-center" / "workspace.yaml")
    with store.memory_backend() as graph:
        plan = graph.connect().execute(
            "EXPLAIN QUERY PLAN SELECT id FROM nodes WHERE file_path = ?",
            ("src/main/java/OrderController.java",),
        ).fetchall()

    assert any("idx_nodes_file_path" in str(row[3]) for row in plan)


def test_project_subgraph_uses_project_join_without_parameter_blowup(tmp_path: Path) -> None:
    store = WorkspaceStore(tmp_path / ".memory-center" / "workspace.yaml")
    with store.memory_backend() as graph:
        plan = graph.connect().execute(
            """
            EXPLAIN QUERY PLAN
            SELECT edge.id
            FROM edges AS edge
            JOIN nodes AS source_node ON source_node.id = edge.source_id
            JOIN nodes AS target_node ON target_node.id = edge.target_id
            WHERE source_node.project = ? AND target_node.project = ?
            """,
            ("order-service", "order-service"),
        ).fetchall()

    assert any("idx_nodes_project" in str(row[3]) for row in plan)


def test_cross_service_router_uses_contracts_topology_and_parallel_shards(tmp_path: Path) -> None:
    from tests.fixtures import copy_demo_workspace

    workspace = copy_demo_workspace(tmp_path)
    store = WorkspaceStore(workspace)
    reindex_workspace(load_workspace_config(workspace), store, parallel=False)

    route = route_cross_service_shards(workspace, "ArticleFeignClient 全链路", tier="standard")
    evidence = query_cross_service_shards(workspace, "ArticleFeignClient", route)
    gate = evaluate_cross_shard_replay(workspace, ["ArticleFeignClient", "article-service"], tier="fast")

    assert route["available"] is True
    assert "common-api" in route["selected_projects"]
    assert evidence["source"] == "parallel_service_shards"
    assert evidence["queried_projects"]
    assert gate["samples"] == 2


def test_cross_shard_fusion_deduplicates_evidence_and_checks_generation(tmp_path: Path) -> None:
    from tests.fixtures import copy_demo_workspace

    workspace = copy_demo_workspace(tmp_path)
    store = WorkspaceStore(workspace)
    reindex_workspace(load_workspace_config(workspace), store, parallel=False)
    route = route_cross_service_shards(workspace, "ArticleFeignClient", tier="standard")
    evidence = query_cross_service_shards(workspace, "ArticleFeignClient", route)
    fused = fuse_cross_shard_result(workspace, "ArticleFeignClient", {"matches": evidence["matches"]}, route, evidence)
    gate = evaluate_cross_shard_fusion(
        workspace,
        [{"query": "ArticleFeignClient", "expected_projects": ["common-api"]}],
    )

    assert fused["generation"]["consistent"] is True
    assert fused["normalized_matches"]
    assert fused["conclusions"]
    assert gate["passed"] is True


def test_unified_graph_mode_skips_shards_isolates_projects_and_drops_redundant_indexes(tmp_path: Path) -> None:
    """P2 统一图模式：不生成服务分片、只保留 1 个内层代际、查询严格按项目隔离、删除冗余边索引。"""
    from memory_center.core.indexing.shards import unified_graph_mode_enabled
    from memory_center.core.orchestrator.lookup_execution import execute_hybrid_retrieval
    from memory_center.core.retrieval.cross_service import _query_one_shard
    from tests.fixtures import copy_demo_workspace

    workspace = copy_demo_workspace(tmp_path)
    store = WorkspaceStore(workspace)
    config = load_workspace_config(workspace)
    reindex_workspace(config, store, parallel=False, write_service_shards=False, keep_inner_generations=1)

    control = index_control_status(store)
    generation = control["active_generation"]
    gen_root = store.index_dir / "generations" / generation
    assert unified_graph_mode_enabled(store) is True
    assert not (gen_root / "services").exists()
    assert len([p for p in (store.index_dir / "generations").iterdir() if p.is_dir()]) == 1

    # 验证冗余单列索引 idx_edges_source / idx_edges_target 已移除，复合索引仍存在。
    with RuntimeStore(store.graph_db_path) as graph:
        idx_names = {
            r[0] for r in graph.connect().execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        }
        assert "idx_edges_source" not in idx_names
        assert "idx_edges_target" not in idx_names
        assert "idx_edges_source_type" in idx_names
        assert "idx_edges_target_type" in idx_names

    # 验证项目隔离：统一图模式下跨服务查询与混合检索不得泄漏兄弟项目节点。
    hits = _query_one_shard(store, generation, "common-api", "ArticleFeignClient", limit=10)
    assert hits
    assert all(h["project"] == "common-api" for h in hits)
    assert all(h["source"] in {"unified_graph_project_scoped", "service_json_shard"} for h in hits)

    result, shard_used, shard_available = execute_hybrid_retrieval(
        store,
        workspace,
        "ArticleFeignClient",
        config=None,
        node_types=None,
        limit=10,
        freshness={},
        learned_weights={},
        effective_project="common-api",
    )
    assert shard_used is False
    assert shard_available is True
    assert result["index_source"] == "unified_graph_project_scoped"
    assert all(str((row.get("node") or row).get("project", "")) == "common-api" for row in result["results"])


def test_p3_compaction_mirror_zlib_edge_metadata_and_no_bm25(tmp_path: Path) -> None:
    """P3a+P3b：index_mirror 透明 zlib 压缩、边元数据去空噪点、关闭 inv_postings 后仍可检索。"""
    from memory_center.core.storage.graph import _edge_metadata
    from memory_center.core.storage.memory_backend import decode_mirror_payload, encode_mirror_payload
    from tests.fixtures import copy_demo_workspace

    # 1. index_mirror 透明压缩与旧明文兼容
    large = [{"symbol": f"OrderService_{i}", "file": f"svc/Order_{i}.java"} for i in range(400)]
    enc = encode_mirror_payload(large)
    assert isinstance(enc, bytes) and enc.startswith(b"MCZ1")
    assert len(enc) < len(json.dumps(large)) * 0.35
    assert decode_mirror_payload(enc) == large
    small = {"ok": True}
    assert isinstance(encode_mirror_payload(small), str)
    assert decode_mirror_payload('{"legacy": 1}') == {"legacy": 1}

    # 2. _edge_metadata 去空噪声但保留 evidence_level 与有效证据
    meta = _edge_metadata("CALLS_METHOD", {
        "receiver": "",
        "receiver_type": "OrderService",
        "target_file": "",
        "evidence": {"receiver": "", "line": 42, "method_name": "save"},
    })
    assert "receiver" not in meta
    assert "target_file" not in meta
    assert meta["receiver_type"] == "OrderService"
    assert meta["evidence"] == {"line": 42, "method_name": "save"}
    assert meta["evidence_level"]

    # 3. materialize_bm25=False 清空/跳过 inv_postings 与 inv_docs，检索仍走 node_search FTS5
    workspace = copy_demo_workspace(tmp_path)
    store = WorkspaceStore(workspace)
    reindex_workspace(
        load_workspace_config(workspace),
        store,
        parallel=False,
        write_service_shards=False,
        keep_inner_generations=1,
        materialize_bm25=False,
    )
    with RuntimeStore(store.graph_db_path) as graph:
        conn = graph.connect()
        assert conn.execute("SELECT COUNT(*) FROM inv_docs").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM inv_postings").fetchone()[0] == 0
        assert graph.find_nodes("ArticleFeignClient", limit=5)
