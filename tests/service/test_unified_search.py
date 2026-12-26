"""Personal profile, review sources and authorization through real HTTP and MCP."""

import pytest
from fastapi.testclient import TestClient

from memory_center.service.app import create_service_app
from memory_center.service.config import ServiceConfig
from tests.service.test_personal import invoke
from tests.service.test_personal import personal_database as personal_database
from tests.service.test_platform import call, mcp_connect


def tools(client, headers):
    response = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    return {i["name"] for i in response.json()["result"]["tools"]}


def test_follow_up_review(tmp_path, personal_database):
    config = ServiceConfig(tmp_path, database_url=personal_database)
    with TestClient(create_service_app(config), base_url="http://localhost") as client:
        h = mcp_connect(client)

        def do(tool, action, **kw):
            result = invoke(client, h, "assistant_" + tool, action, **kw)
            assert not result.get("isError"), result
            return result["structuredContent"]

        todos = [do("todo", "create", title="核对" + k) for k in ("甲", "乙", "丙", "丁")]
        for todo in todos[:2]:
            do("todo", "complete", todo_id=todo["id"], revision=1)
        options = dict(start="2000-01-01", end="2100-01-01", timezone="Asia/Shanghai")
        args = dict(**options, limit=1, include_follow_ups=True)
        first = do("review", "collect", **args)
        assert first["coverage"] == "partial"
        page = first["follow_ups"]
        second = do("review", "collect", **args, follow_up_cursors=page["next_cursors"])["follow_ups"]
        assert second["coverage"] == "complete"
        for state in ("open", "done"):
            assert page[state][0]["id"] != second[state][0]["id"]
        mismatch = dict(args, timezone="UTC", follow_up_cursors=page["next_cursors"])
        assert invoke(client, h, "assistant_review", "collect", **mismatch)["isError"]
        source = dict(kind="todo", id=todos[0]["id"], revision=2)
        review = do("review", "save", **options, summary="核对完成", sources=[source])
        assert not do("review", "read", review_id=review["id"])["sources"][0]["changed"]
        candidate = do(
            "candidate",
            "create",
            title="核对经验",
            content="核对完成",
            applicability="本次",
            sources=[dict(kind="review", id=review["id"], revision=1)],
        )
        ref = dict(candidate_id=candidate["id"], revision=1)
        preview = do("candidate", "preview", **ref)
        published = do("candidate", "publish", **ref, confirmation_token=preview["confirmation_token"])
        assert published["reusable"]
        found = client.post("/api/v1/personal/search", json={"query": "核对"}).json()
        assert {i["source_kind"] for i in found["items"]} == {"review", "todo", "personal_knowledge"}
        do("todo", "reopen", todo_id=source["id"], revision=2)
        assert do("review", "read", review_id=review["id"])["sources"][0]["changed"]
        assert not do("candidate", "read", candidate_id=candidate["id"])["reusable"]
        assert invoke(client, h, "assistant_review", "save", **options, summary="旧版", sources=[source])["isError"]


def test_personal_profile(tmp_path):
    app = create_service_app(ServiceConfig(tmp_path, profile="personal"))
    with TestClient(app, base_url="http://localhost") as client:
        h = mcp_connect(client)
        assert tools(client, h) == {
            "mc_service_status",
            "assistant_search",
            "assistant_record",
            "assistant_todo",
            "assistant_review",
            "assistant_knowledge",
        }
        paths = app.openapi()["paths"]
        assert "/api/v1/handoffs" not in paths
        assert "/api/v1/chat-model" not in paths
        assert "/api/v1/governance/skill-sources" not in paths
        assert (
            client.post("/api/v1/governance/assistant_skill", json={"parameters": {"action": "list"}}).status_code
            != 200
        )
        assert not call(client, h, "assistant_search", {"request": {"query": "测试"}}).get("isError")
        for i in range(3):
            invoke(client, h, "assistant_todo", "create", title="测试" + str(i), record_content="测试原文")
        request = {"query": "测试", "limit": 1}
        ids = []
        for _ in range(8):
            page = call(client, h, "assistant_search", {"request": request})["structuredContent"]
            ids.extend(i["id"] for i in page["items"])
            if not page["next_cursor"]:
                break
            request["cursor"] = page["next_cursor"]
        assert len(ids) == len(set(ids)) == 6
        assert call(client, h, "assistant_search", {"request": dict(request, query="另一条")})["isError"]


def test_search_opt_in(tmp_path):
    config = ServiceConfig(tmp_path, auth_mode="token")
    with TestClient(create_service_app(config), base_url="http://localhost") as client:
        admin = {"Authorization": "Bearer " + (tmp_path / "admin-token").read_text()}

        def token(**extra):
            body = dict(name="reader", workspace_ids=[], personal="read", **extra)
            result = client.post("/api/v1/credentials", headers=admin, json=body)
            return mcp_connect(client, result.json()["token"])

        old, new = token(), token(tools=["assistant_search"])
        assert "assistant_search" not in tools(client, old)
        assert tools(client, new) == {"assistant_search"}
        for source in ("project", "wiki"):
            request = dict(query="test", sources=[source])
            if source == "project":
                request["workspace_id"] = "ws_example"
            assert call(client, new, "assistant_search", {"request": request})["isError"]
        assert call(client, old, "assistant_search", {"request": {"query": "test"}})["isError"]


def test_personal_switch_keeps_workspace_and_disables_generation(tmp_path):
    data = tmp_path / "data"
    project = tmp_path / "example"
    project.mkdir()
    (project / "pyproject.toml").write_text('[project]\nname="demo"')

    with TestClient(create_service_app(ServiceConfig(data)), base_url="http://localhost") as client:
        workspace = client.post("/api/v1/workspaces", json={"name": "Demo", "root": str(project)}).json()[
            "workspace_id"
        ]
    with TestClient(create_service_app(ServiceConfig(data, profile="personal")), base_url="http://localhost") as client:
        assert client.post("/api/v1/handoffs", json={}).status_code == 404
        for kind in ("wiki", "memory"):
            result = client.post(f"/api/v1/workspaces/{workspace}/knowledge-tasks", json={"kind": kind})
            assert result.json()["error"]["code"] == "FORBIDDEN"


def test_restricted_search_and_refresh_only(tmp_path):
    config = ServiceConfig(tmp_path, auth_mode="token", profile="personal")
    with TestClient(create_service_app(config), base_url="http://localhost") as client:
        admin = {"Authorization": "Bearer " + (tmp_path / "admin-token").read_text()}
        body = dict(
            name="notes", workspace_ids=[], personal="read", tools=["assistant_search"], search_sources=["record"]
        )
        token = client.post("/api/v1/credentials", headers=admin, json=body).json()["token"]
        h = mcp_connect(client, token)
        for action in ("records", "todos"):
            params = (
                dict(action="capture", content="雨天") if action == "records" else dict(action="create", title="雨天")
            )
            client.post("/api/v1/personal/" + action, headers=admin, json=params).raise_for_status()
        result = call(client, h, "assistant_search", {"request": {"query": "雨天"}})["structuredContent"]
        assert result["sources"] == {"record": "complete"}
        assert len(result["items"]) == 1
        assert call(client, h, "assistant_search", {"request": {"query": "雨天", "sources": ["todo"]}})["isError"]


def test_shared_origin_for_note_and_follow_up(tmp_path):
    with TestClient(create_service_app(ServiceConfig(tmp_path)), base_url="http://localhost") as client:
        h = mcp_connect(client)
        todo = invoke(client, h, "assistant_todo", "create", title="复查", record_content="原文")["structuredContent"]
        sources = [dict(kind="record", **todo["source"]), dict(kind="todo", id=todo["id"], revision=1)]
        review = invoke(
            client,
            h,
            "assistant_review",
            "save",
            sources=sources,
            summary="保留原文",
            start="2000-01-01",
            end="2100-01-01",
        )["structuredContent"]
        candidate = invoke(
            client,
            h,
            "assistant_candidate",
            "create",
            title="经验",
            content="一次",
            applicability="本次",
            sources=[dict(kind="review", id=review["id"], revision=1)],
        )
        preview = invoke(
            client, h, "assistant_candidate", "preview", candidate_id=candidate["structuredContent"]["id"], revision=1
        )["structuredContent"]
        assert preview["evidence"]["root_count"] == 1
        assert preview["evidence"]["observations"] == 2


def test_service_profile_independent_of_workspace_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_CENTER_PROFILE", "team.yaml")
    monkeypatch.delenv("MEMORY_CENTER_SERVICE_PROFILE", raising=False)
    assert ServiceConfig(tmp_path).profile == "full"
    monkeypatch.setenv("MEMORY_CENTER_SERVICE_PROFILE", "personal")
    assert ServiceConfig(tmp_path).profile == "personal"
    monkeypatch.setenv("MEMORY_CENTER_SERVICE_PROFILE", "unknown")
    with pytest.raises(ValueError, match="MEMORY_CENTER_SERVICE_PROFILE"):
        ServiceConfig(tmp_path)


def test_publication_retry_after_receipt_failure(tmp_path, monkeypatch):
    from memory_center.core.foundation.catalog import CatalogError
    from memory_center.platform.personal_candidates import core

    monkeypatch.delenv("MEMORY_CENTER_PERSONAL_WIKI_WRITE_ROOT", raising=False)
    app = create_service_app(ServiceConfig(tmp_path))
    with TestClient(app, base_url="http://localhost") as client:
        h = mcp_connect(client)
        service = app.state.platform.personal_candidates
        record = invoke(client, h, "assistant_record", "capture", content="RetryEvidence")["structuredContent"]
        item = invoke(
            client,
            h,
            "assistant_candidate",
            "create",
            title="RetryEvidence",
            content="RetryEvidence",
            applicability="测试",
            sources=[dict(kind="record", id=record["id"], revision=1)],
        )["structuredContent"]
        ref = dict(candidate_id=item["id"], revision=1)
        preview = invoke(client, h, "assistant_candidate", "preview", **ref)["structuredContent"]
        ref["confirmation_token"] = preview["confirmation_token"]
        path = preview["publication_preview"]["path"]

        def fail(*args, **kwargs):
            raise CatalogError("REVISION_CONFLICT", "simulated failure")

        with monkeypatch.context() as patch:
            patch.setattr(service, "_update", fail)
            assert invoke(client, h, "assistant_candidate", "publish", **ref)["isError"]
        target = service.root / path
        stamp = target.stat().st_mtime_ns
        assert call(client, h, "assistant_knowledge", dict(action="read", path=path))["isError"]
        with monkeypatch.context() as patch:
            patch.setattr(core.indexer, "build_index", fail)
            receipt = invoke(client, h, "assistant_candidate", "publish", **ref)["structuredContent"]
            assert receipt["index_status"] == "pending"
        assert target.stat().st_mtime_ns == stamp
        assert receipt["reusable"]
        result = call(
            client, h, "assistant_search", {"request": {"query": "RetryEvidence", "sources": ["personal_knowledge"]}}
        )
        assert [r["id"] for r in result["structuredContent"]["items"]] == [item["id"]]
