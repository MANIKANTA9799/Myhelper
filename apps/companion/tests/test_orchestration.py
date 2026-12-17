from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading
import time

from fastapi.testclient import TestClient
import pytest

from myhelper_companion.api import create_app
from myhelper_companion.orchestration import Orchestrator
from myhelper_companion.orchestration.service import LeaseLost, RunConflict, RunNotFound
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.storage.database import Database


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "example.py").write_text("class Widget:\n    pass\n", encoding="utf-8")
    index = RepositoryIndexer(Database(tmp_path / "data.sqlite3"))
    registered = index.register(root)
    index.refresh(root)
    return index, registered.id, root


def test_sequential_plan_persists_evidence_without_source_content(project):
    index, pid, _ = project
    service = Orchestrator(index)
    run = service.create(pid, "Explain Widget")
    assert run["status"] == "queued"
    assert [t["status"] for t in run["tasks"]] == ["pending", "pending"]
    first = service.step(pid, run["id"])
    assert [t["status"] for t in first["tasks"]] == ["succeeded", "pending"]
    finished = service.execute(pid, run["id"])
    assert finished["status"] == "succeeded"
    assert finished["tasks"][0]["result"]["file_count"] == 1
    sources = finished["tasks"][1]["result"]["sources"]
    assert sources[0]["path"] == "example.py"
    assert "class Widget" not in str(finished)
    assert [e["event"] for e in finished["events"]] == [
        "created", "started", "succeeded", "started", "succeeded"
    ]
    assert Orchestrator(index).get(pid, run["id"]) == finished
    assert service.execute(pid, run["id"]) == finished
    with pytest.raises(RunConflict):
        service.retry(pid, run["id"])


def test_expired_lease_is_fenced_and_requires_explicit_retry(project):
    index, pid, _ = project
    now = [1_000_000_000]
    service = Orchestrator(index, lease_seconds=3, clock=lambda: now[0])
    rid = service.create(pid, "Widget")["id"]
    token, _, context = service._claim(pid, rid)
    now[0] += 4_000_000_000
    assert not service._heartbeat(context.task_id, token)
    recovered = service.recover(pid, rid)
    assert recovered["status"] == "interrupted"
    with pytest.raises(RunConflict):
        service.step(pid, rid)
    service.retry(pid, rid)
    with pytest.raises(LeaseLost):
        service._finish(pid, rid, context.task_id, token, '{"stale": true}', None)
    finished = service.execute(pid, rid)
    assert finished["status"] == "succeeded"
    assert finished["tasks"][0]["attempt"] == 2
    assert "stale" not in str(finished["tasks"][0]["result"])


def test_failure_is_redacted_and_retry_preserves_completed_tasks(project):
    index, pid, _ = project
    service = Orchestrator(index)
    original = service.agents["context_selection"]

    class BrokenAgent:
        def execute(self, context):
            raise ValueError("private source or credentials")

    service.agents["context_selection"] = BrokenAgent()
    rid = service.create(pid, "Widget")["id"]
    failed = service.execute(pid, rid)
    assert failed["status"] == "failed"
    assert failed["tasks"][1]["error"] == "Agent failed: ValueError"
    assert "private source" not in str(failed)
    service.agents["context_selection"] = original
    service.retry(pid, rid)
    finished = service.execute(pid, rid)
    assert [t["attempt"] for t in finished["tasks"]] == [1, 2]


def test_single_claim_and_live_heartbeats(project):
    index, pid, _ = project
    started, release = threading.Event(), threading.Event()

    class SlowAgent:
        def execute(self, context):
            started.set()
            if not release.wait(5):
                raise RuntimeError("test timed out")
            return {"ok": True}

    service = Orchestrator(index, lease_seconds=1.5)
    service.agents["repository_inventory"] = SlowAgent()
    rid = service.create(pid, "Widget")["id"]
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(service.step, pid, rid)
        try:
            assert started.wait(3)
            initial = service.get(pid, rid)["tasks"][0]["heartbeat_at_ns"]
            deadline = time.monotonic() + 4
            while service.get(pid, rid)["tasks"][0]["heartbeat_at_ns"] == initial:
                assert time.monotonic() < deadline
                time.sleep(0.05)
            with pytest.raises(RunConflict):
                service.step(pid, rid)
            assert service.recover(pid, rid)["status"] == "running"
        finally:
            release.set()
        assert future.result(timeout=5)["tasks"][0]["status"] == "succeeded"


def test_project_isolation_and_index_requirement(project, tmp_path):
    index, pid, _ = project
    other = tmp_path / "other"
    other.mkdir()
    other_id = index.register(other).id
    service = Orchestrator(index)
    with pytest.raises(RunConflict):
        service.create(other_id, "Widget")
    rid = service.create(pid, "Widget")["id"]
    with pytest.raises(RunNotFound):
        service.get(other_id, rid)
    with pytest.raises(RunNotFound):
        service.step(other_id, rid)
    assert service.list_runs(other_id) == []


def test_api_requires_authentication_and_runs_plan(project):
    index, pid, _ = project
    token = "test-token-for-orchestration-123456"
    headers = {"Authorization": "Bearer " + token}
    with TestClient(create_app(token=token, index=index), base_url="http://127.0.0.1") as client:
        base = f"/projects/{pid}/runs"
        assert client.post(base, json={"request": "Widget"}).status_code == 401
        created = client.post(base, headers=headers, json={"request": "Widget"})
        assert created.status_code == 201
        rid = created.json()["id"]
        assert client.get(base, headers=headers).json()[0]["id"] == rid
        assert client.post(f"{base}/{rid}/execute", headers=headers).json()["status"] == "succeeded"
        assert client.post(f"{base}/{rid}/retry", headers=headers).status_code == 409


def test_version_three_migration_preserves_data(tmp_path):
    path = tmp_path / "v3.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA application_id = 1296583760")
        connection.execute("PRAGMA user_version = 3")
        connection.execute("CREATE TABLE projects (id INTEGER PRIMARY KEY, root TEXT UNIQUE, indexed_at_ns INTEGER)")
        connection.execute("INSERT INTO projects VALUES (1, 'existing', 123)")
    with Database(path).connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 8
        assert connection.execute("SELECT root FROM projects").fetchone()[0] == "existing"
        assert connection.execute("SELECT COUNT(*) FROM task_runs").fetchone()[0] == 0
