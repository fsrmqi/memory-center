"""Independent MCP connections to one local personal space."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from memory_center.service.app import create_service_app
from memory_center.service.config import ServiceConfig
from tests.service.test_personal import invoke
from tests.service.test_personal import personal_database as personal_database
from tests.service.test_platform import mcp_connect


@pytest.mark.parametrize("profile", ["full", "personal"])
def test_local_agents_share_updates(tmp_path, profile, personal_database):
    config = ServiceConfig(tmp_path, database_url=personal_database, profile=profile)
    app = create_service_app(config)
    with TestClient(app, base_url="http://localhost") as client:
        a, b = mcp_connect(client), mcp_connect(client)
        assert a["Mcp-Session-Id"] != b["Mcp-Session-Id"]
        response = client.post("/mcp", headers=a, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert "mc_project_handoff" not in {t["name"] for t in response.json()["result"]["tools"]}
        assert client.post("/api/v1/handoffs", json={}).status_code == 404
        assert "/api/v1/handoffs" not in app.openapi()["paths"]

        def do(actor, tool, action, **args):
            result = invoke(client, actor, "assistant_" + tool, action, **args)
            assert not result.get("isError"), result
            return result["structuredContent"]

        note = do(a, "record", "capture", content="请复核日志", tags=["check-1"], source="agent-a")
        assert do(b, "record", "search", tag="check-1")["items"][0]["id"] == note["id"]
        todo = do(b, "todo", "create", title="检查日志", source=dict(id=note["id"], revision=1))
        assert do(a, "todo", "list")["items"][0]["id"] == todo["id"]
        do(a, "todo", "complete", todo_id=todo["id"], revision=1)
        assert do(b, "todo", "list", state="done")["items"][0]["revision"] == 2
        reply = do(b, "record", "capture", content="已复核", tags=["check-1"], source="agent-b")
        assert do(a, "record", "read", record_id=reply["id"])["content"] == "已复核"

        def update(actor):
            return invoke(
                client, actor, "assistant_record", "update", record_id=note["id"], revision=1, content="已完成"
            )

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(update, [a, b]))
        assert sum(bool(r.get("isError")) for r in results) == 1
        assert do(b, "record", "read", record_id=note["id"])["revision"] == 2
        review = do(
            b,
            "review",
            "save",
            start="2000-01-01",
            end="2100-01-01",
            summary="完成",
            sources=[dict(kind="todo", id=todo["id"], revision=2)],
        )
        assert do(a, "review", "read", review_id=review["id"])["summary"] == "完成"


def test_retired_tables_and_grants(tmp_path):
    config = ServiceConfig(tmp_path, auth_mode="token")
    app = create_service_app(config)
    with TestClient(app, base_url="http://localhost"):
        platform = app.state.platform
        with platform.store.db.connection(write=True) as db:
            assert not db.execute(
                "SELECT name FROM sqlite_master WHERE name IN ('project_handoffs','handoff_operations','handoff_receipts')"
            ).fetchall()
            db.execute("CREATE TABLE project_handoffs(id TEXT PRIMARY KEY, state TEXT, payload TEXT)")
            db.execute("INSERT INTO project_handoffs VALUES('legacy','claimed','original')")
        credential = platform.access.issue("old", [], personal="read", tools=["assistant_record"])
        platform.store.update(
            "credential",
            credential["id"],
            {"tools": ["assistant_record", "mc_project_handoff"]},
            credential["revision"],
        )

    app = create_service_app(ServiceConfig(tmp_path, auth_mode="token", profile="personal"))
    with TestClient(app, base_url="http://localhost") as client:
        platform = app.state.platform
        with platform.store.db.connection() as db:
            assert db.execute("SELECT payload FROM project_handoffs WHERE id='legacy'").fetchone()[0] == "original"
        assert platform.access.authenticate(credential["token"]).tools == {"assistant_record"}
        h = mcp_connect(client, credential["token"])
        assert invoke(client, h, "mc_project_handoff", "list", workspace_id="example")["isError"]
        assert not invoke(client, h, "assistant_record", "search").get("isError")
