"""Agent continuity through the public MCP and HTTP contracts."""

import pytest
from fastapi.testclient import TestClient

from memory_center.service.app import create_service_app
from memory_center.service.config import ServiceConfig
from tests.service.test_personal import invoke
from tests.service.test_personal import personal_database as personal_database
from tests.service.test_platform import call, mcp_connect


def success(result):
    assert not result.get("isError"), result
    return result["structuredContent"]


def publish(client, agent, source):
    def run(action, **params):
        return invoke(client, agent, "assistant_knowledge", action, **params)

    draft = success(run("create", title="CacheProbe", content="先检查缓存", applicability="示例", sources=[source]))
    assert draft["knowledge_state"] == "draft"
    ref = dict(knowledge_id=draft["id"], revision=1)
    assert run("publish", **ref)["isError"]
    preview = success(run("preview", **ref))
    published = success(run("publish", **ref, confirmation_token=preview["confirmation_token"]))
    assert published["knowledge_state"] == "current"
    assert published["knowledge_id"] == ref["knowledge_id"]
    return published


@pytest.mark.parametrize("profile", ["personal", "full"])
def test_shared_knowledge(tmp_path, profile, personal_database, monkeypatch):
    monkeypatch.delenv("MEMORY_CENTER_PERSONAL_WIKI_WRITE_ROOT", raising=False)
    config = ServiceConfig(tmp_path, database_url=personal_database, profile=profile)
    with TestClient(create_service_app(config), base_url="http://localhost") as c:
        a, b = mcp_connect(c), mcp_connect(c)
        note = success(invoke(c, a, "assistant_record", "capture", content="记录", tags=["case"]))
        todo = success(invoke(c, a, "assistant_todo", "create", title="检查", source=dict(id=note["id"], revision=1)))
        item = publish(c, a, dict(kind="todo", id=todo["id"], revision=1))
        ident = item["id"]
        old = c.post("/api/v1/personal/candidates", json=dict(action="read", candidate_id=ident))
        assert old.json()["publication"] == item["publication"]
        assert success(invoke(c, b, "assistant_knowledge", "read", knowledge_id=ident))["reusable"]
        search = success(invoke(c, b, "assistant_knowledge", "search", query="CacheProbe"))
        assert [r["id"] for r in search["items"]] == [ident]

        def context():
            return success(invoke(c, b, "assistant_record", "context", tag="case"))

        data = context()
        assert data["records"][0]["id"] == note["id"]
        assert data["todos"][0]["id"] == todo["id"]
        assert data["knowledge"][0]["knowledge_id"] == ident
        assert not success(invoke(c, b, "assistant_record", "context", tag="unrelated"))["knowledge"]
        success(invoke(c, b, "assistant_todo", "complete", todo_id=todo["id"], revision=1))
        assert not context()["knowledge"]
        read = c.post("/api/v1/personal/knowledge", json=dict(action="read", knowledge_id=ident))
        assert read.json()["knowledge_state"] == "needs_review"
        assert not success(invoke(c, b, "assistant_knowledge", "search", query="CacheProbe"))["items"]


def workspace(c, tmp, name, headers=None):
    path = tmp / name
    path.mkdir()
    (path / "pyproject.toml").write_text('[project]\nname="demo"')
    return c.post("/api/v1/workspaces", headers=headers, json=dict(name=name, root=str(path))).json()["workspace_id"]


def test_project_continuity(tmp_path, personal_database, monkeypatch):
    monkeypatch.delenv("MEMORY_CENTER_PERSONAL_WIKI_WRITE_ROOT", raising=False)
    config = ServiceConfig(tmp_path / "data", database_url=personal_database)
    with TestClient(create_service_app(config), base_url="http://localhost") as c:
        wid = workspace(c, tmp_path, "project")
        a, b = mcp_connect(c), mcp_connect(c)
        params = dict(workspace_id=wid, intent="排查", topic="cache")
        session = success(call(c, a, "mc_start", params))
        checkpoint = dict(session_id=session["id"], progress="已检查缓存", next_step="核对日志", revision=1)
        saved = success(call(c, a, "mc_resume", checkpoint))
        assert saved["revision"] == 2
        assert call(c, b, "mc_resume", checkpoint)["isError"]
        second = success(call(c, b, "mc_start", params))
        assert second["context"]["sessions"][0]["next_step"] == "核对日志"
        assert second["id"] != session["id"]
        other = success(call(c, b, "mc_start", dict(params, topic="different")))
        assert not other["context"]["sessions"]
        other = success(call(c, b, "mc_start", dict(params, workspace_id=workspace(c, tmp_path, "other"))))
        assert not other["context"]["sessions"]
        closed = success(call(c, a, "mc_close", dict(session_id=session["id"], outcome="已解决")))
        assert call(c, b, "mc_resume", dict(checkpoint, revision=closed["revision"]))["isError"]
        item = publish(c, a, dict(kind="project_task", id=session["id"], revision=closed["revision"]))
    with TestClient(create_service_app(config), base_url="http://localhost") as c:
        b = mcp_connect(c)
        ctx = success(call(c, b, "mc_start", params))["context"]
        assert ctx["sessions"][0]["summary"] == "已解决"
        assert not ctx["sessions"][0]["next_step"]
        assert ctx["knowledge"][0]["knowledge_id"] == item["id"]


def test_scoped_continuity(tmp_path):
    config = ServiceConfig(tmp_path / "data", auth_mode="token")
    with TestClient(create_service_app(config), base_url="http://localhost") as c:
        admin = {"Authorization": "Bearer " + (config.data_dir / "admin-token").read_text()}
        wid = workspace(c, tmp_path, "demo", admin)

        def agent(tools):
            body = dict(name="agent", writable=True, workspace_ids=[wid], personal="read", tools=tools)
            token = c.post("/api/v1/credentials", headers=admin, json=body).json()["token"]
            return mcp_connect(c, token)

        a, b = [agent(["mc_start", "mc_resume", "mc_close"]) for _ in range(2)]
        args = dict(workspace_id=wid, intent="progress")
        s = success(call(c, a, "mc_start", args))
        update = dict(session_id=s["id"], revision=1, progress="private")
        success(call(c, a, "mc_resume", update))
        assert not success(call(c, b, "mc_start", args))["context"]["sessions"]
        assert call(c, b, "mc_resume", dict(session_id=s["id"]))["isError"]
        read = agent(["mc_start", "mc_resume", "assistant_knowledge", "assistant_record"])
        own = success(call(c, read, "mc_start", args))
        assert call(c, read, "mc_resume", dict(update, session_id=own["id"]))["isError"]
        assert call(c, read, "assistant_knowledge", dict(action="status"))["isError"]
        assert invoke(c, read, "assistant_knowledge", "create", title="x")["isError"]
        assert not success(invoke(c, read, "assistant_knowledge", "list"))["items"]


def test_review_context_and_legacy_wiki(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORY_CENTER_PERSONAL_WIKI_WRITE_ROOT", raising=False)
    with TestClient(create_service_app(ServiceConfig(tmp_path)), base_url="http://localhost") as c:
        a, b = mcp_connect(c), mcp_connect(c)
        note = success(invoke(c, a, "assistant_record", "capture", content="来源", tags=["review-test"]))
        review = success(
            invoke(
                c,
                a,
                "assistant_review",
                "save",
                summary="一次观察",
                start="2000-01-01",
                end="2100-01-01",
                sources=[dict(kind="record", id=note["id"], revision=1)],
            )
        )
        item = publish(c, a, dict(kind="review", id=review["id"], revision=1))

        def ctx():
            return success(invoke(c, b, "assistant_record", "context", tag="review-test"))["knowledge"]

        assert [k["knowledge_id"] for k in ctx()] == [item["id"]]
        path = item["publication"]["path"]
        page = success(invoke(c, b, "assistant_knowledge", "read", path=path))
        assert page["knowledge_status"]["id"] == item["id"]
        assert page["content"] == success(call(c, b, "assistant_knowledge", dict(action="read", path=path)))["content"]
        assert invoke(c, b, "assistant_knowledge", "read", path=path, knowledge_id=item["id"])["isError"]
        result = success(
            invoke(
                c,
                b,
                "assistant_knowledge",
                "feedback",
                knowledge_id=item["id"],
                revision=item["revision"],
                outcome="counterexample",
                note="发现例外",
            )
        )
        assert result["knowledge_state"] == "needs_review"
        assert not ctx()
        assert not success(invoke(c, b, "assistant_knowledge", "read", path=path))["content"]
        assert c.post("/api/v1/personal/knowledge", json=dict(action="search", query=" ")).is_error


def test_no_implicit_context_grants(tmp_path):
    config = ServiceConfig(tmp_path, auth_mode="token", profile="personal")
    with TestClient(create_service_app(config), base_url="http://localhost") as c:
        admin = {"Authorization": "Bearer " + (tmp_path / "admin-token").read_text()}
        note = c.post(
            "/api/v1/personal/records", headers=admin, json=dict(action="capture", content="ok", tags=["case"])
        ).json()
        c.post(
            "/api/v1/personal/todos",
            headers=admin,
            json=dict(action="create", title="hidden", source=dict(id=note["id"], revision=1)),
        ).raise_for_status()
        user = c.post(
            "/api/v1/credentials",
            headers=admin,
            json=dict(name="notes", workspace_ids=[], personal="read", tools=["assistant_record"]),
        ).json()
        agent = mcp_connect(c, user["token"])
        ctx = success(invoke(c, agent, "assistant_record", "context", tag="case"))
        assert ctx["records"] and not ctx["todos"] and not ctx["knowledge"]
        assert invoke(c, agent, "assistant_knowledge", "list")["isError"]


def test_automatic_context_scoped_directory_and_handoff(tmp_path):
    with TestClient(create_service_app(ServiceConfig(tmp_path / 'data')), base_url='http://localhost') as c:
        wid = workspace(c, tmp_path, 'first')
        a, b = mcp_connect(c), mcp_connect(c)
        root = tmp_path / 'first'
        (root / '.git').mkdir()
        head = root / '.git' / 'HEAD'
        head.write_text('ref: refs/heads/main\n')
        task = dict(intent='检查订单', topic='order')
        first = success(call(c, a, 'mc_start', task))
        assert first['workspace_id'] == wid and first['initial_state']['branch'] == 'main'
        workspace(c, tmp_path, 'second')
        assert call(c, a, 'mc_start', task)['isError']
        args = dict(task, cwd=str(root))
        other = success(call(c, b, 'mc_start', args))
        assert other['context']['possible_overlap'][0]['session_id'] == first['id']
        head.write_text('ref: refs/heads/next\n')
        closed = success(call(c, a, 'mc_close', dict(session_id=first['id'], outcome='checked', next_step='验证调用方')))
        assert closed['observed_changes']['branch_changed']
        ctx = success(call(c, b, 'mc_start', args))['context']
        assert ctx['next_steps'] == ['验证调用方'] and ctx['current_state']['branch'] == 'next'
        inherited = success(call(c, b, 'mc_start', dict(workspace_id=wid, intent='继续上次的工作')))
        assert inherited['topic'] == 'order' and inherited['context']['next_steps'] == ['验证调用方']
