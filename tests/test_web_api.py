import time

import pytest

from ian import container
from ian.domain.models import Credentials


@pytest.fixture
def client(monkeypatch):
    from starlette.testclient import TestClient

    monkeypatch.setenv("IAN_ENABLE_FAKE", "1")
    for f in (container.service, container.context, container.tasks, container.jobs,
              container.workspace_repo, container.deliberation):
        f.cache_clear()
    container.service().vault.save(Credentials("fake", "default"))
    from ian.interfaces.web.app import TOKEN, create_app

    with TestClient(create_app()) as c:
        c.headers.update({"x-ian-token": TOKEN})
        yield c
    for f in (container.service, container.context, container.tasks, container.jobs,
              container.workspace_repo, container.deliberation):
        f.cache_clear()


def test_api_requires_token(client):
    r = client.get("/api/state", headers={"x-ian-token": "wrong"})
    assert r.status_code == 403


def test_index_injects_token(client):
    from ian.interfaces.web.app import TOKEN

    assert TOKEN in client.get("/").text


def test_task_lifecycle_over_http(client):
    st = client.get("/api/state").json()
    assert any(p["id"] == "fake" and p["logged_in"] for p in st["providers"])
    ws = client.post("/api/workspaces", json={"name": "Demo"}).json()
    task = client.post("/api/tasks", json={
        "workspace_id": ws["id"], "title": "T", "brief": "Compara A y B",
        "assignments": [{"provider": "fake", "approach": "Crítico"},
                        {"provider": "fake", "approach": "Implementador"}]}).json()
    deadline = time.time() + 10
    while time.time() < deadline:
        view = client.get(f"/api/tasks/{task['id']}").json()
        if view["status"] == "done":
            break
        time.sleep(0.1)
    assert view["status"] == "done"
    assert [t["purpose"] for t in view["trace"]] == ["task", "task"]
    assert {t["origin"] for t in view["trace"]} == {"ui"}
    listed = client.get(f"/api/workspaces/{ws['id']}/tasks").json()["tasks"]
    assert listed[0]["id"] == task["id"]


def test_errors_are_json_with_hint(client):
    r = client.post("/api/tasks", json={"workspace_id": "ws_nope", "brief": "x",
                                        "assignments": [{"provider": "fake"}]})
    assert r.status_code == 400 and r.json()["error"]["code"] == "conversation_not_found"


def test_artifact_path_traversal_blocked(client):
    from ian.interfaces.web.app import TOKEN

    r = client.get("/artifact", params={"path": "C:/Windows/win.ini", "t": TOKEN})
    assert r.status_code == 404
    assert client.get("/artifact", params={"path": "x", "t": "bad"},
                      headers={"x-ian-token": ""}).status_code == 403
