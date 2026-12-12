import time

import pytest

from ian import container
from ian.domain.models import Credentials


@pytest.fixture
def client(monkeypatch):
    from starlette.testclient import TestClient

    monkeypatch.setenv("IAN_ENABLE_FAKE", "1")
    for f in (container.service, container.context, container.tasks, container.jobs,
              container.workspace_repo, container.deliberation, container.metrics):
        f.cache_clear()
    container.service().vault.save(Credentials("fake", "default"))
    from ian.interfaces.web.app import TOKEN, create_app

    with TestClient(create_app(), base_url="http://127.0.0.1:8765") as c:
        c.headers.update({"x-ian-token": TOKEN})
        yield c
    for f in (container.service, container.context, container.tasks, container.jobs,
              container.workspace_repo, container.deliberation, container.metrics):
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


def test_metrics_verdict_archive_delete_over_http(client):
    ws = client.post("/api/workspaces", json={"name": "M"}).json()
    task = client.post("/api/tasks", json={
        "workspace_id": ws["id"], "brief": "x",
        "assignments": [{"provider": "fake", "approach": "A"}]}).json()
    deadline = time.time() + 10
    while time.time() < deadline and client.get(f"/api/tasks/{task['id']}").json()[
            "status"] != "done":
        time.sleep(0.1)
    asg = task["assignments"][0]["id"]
    r = client.post(f"/api/tasks/{task['id']}/assignments/{asg}/verdict",
                    json={"verdict": "preferred"}).json()
    assert r["assignments"][0]["verdict"] == "preferred"
    assert client.get("/api/review").json()["total"] == 0  # the only result is rated
    m = client.get("/api/metrics?hours=24").json()
    assert m["totals"]["sent"] >= 1 and m["judgements"]["fake"]["preferred"] == 1
    assert m["recent"][0]["provider"] == "fake"
    fake = next(p for p in client.get("/api/state").json()["providers"] if p["id"] == "fake")
    assert fake["health"]["health"] == "ok"
    client.post(f"/api/tasks/{task['id']}/archive", json={"archived": True})
    assert client.get(f"/api/workspaces/{ws['id']}/tasks").json()["tasks"] == []
    assert client.get(f"/api/workspaces/{ws['id']}/tasks?archived=1").json()["tasks"]
    assert client.delete(f"/api/tasks/{task['id']}").json() == {"deleted": task["id"]}


def test_errors_are_json_with_hint(client):
    r = client.post("/api/tasks", json={"workspace_id": "ws_nope", "brief": "x",
                                        "assignments": [{"provider": "fake"}]})
    assert r.status_code == 400 and r.json()["error"]["code"] == "not_found"
    assert r.json()["error"]["hint"]


def test_artifact_path_traversal_blocked(client):
    from ian.interfaces.web.app import TOKEN

    r = client.get("/artifact", params={"path": "C:/Windows/win.ini", "t": TOKEN})
    assert r.status_code == 404
    assert client.get("/artifact", params={"path": "x", "t": "bad"},
                      headers={"x-ian-token": ""}).status_code == 403
