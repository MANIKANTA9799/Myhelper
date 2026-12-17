from concurrent.futures import ThreadPoolExecutor
import os
import sqlite3

from fastapi.testclient import TestClient
import pytest

from myhelper_companion.api import create_app
from myhelper_companion.memory import Evidence, EvidenceUnavailable, MemoryConflict, MemoryCoordinator
from myhelper_companion.orchestration import Orchestrator
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.storage.database import Database


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "module.py").write_text("class Widget:\n    pass\n", encoding="utf-8")
    (root / ".env").write_text("SECRET=value", encoding="utf-8")
    index = RepositoryIndexer(Database(tmp_path / "data.sqlite3"))
    pid = index.register(root).id
    index.refresh(root)
    return MemoryCoordinator(index), index, pid, root


def test_exact_evidence_acceptance_idempotency_and_history(workspace):
    memory, _, pid, _ = workspace
    evidence = memory.evidence.capture(pid, "module.py", 1, 1)
    args = (pid, "research", "request-1", "widget", "class Widget:", (evidence,), 0)
    proposal = memory.propose(*args)
    assert proposal["status"] == "accepted"
    assert memory.propose(*args) == proposal
    with pytest.raises(MemoryConflict):
        memory.propose(pid, "research", "request-1", "widget", "different", (evidence,), 0)
    assert memory.get_shared(pid, "widget")["freshness"] == "fresh"
    assert [v["version"] for v in memory.history(pid, "widget")] == [1]


def test_interpretation_review_and_version_conflict(workspace):
    memory, _, pid, _ = workspace
    evidence = memory.evidence.capture(pid, "module.py", 1, 2)
    first = memory.propose(pid, "research", "one", "widget", "Widget is a class", (evidence,), 0)
    assert first["status"] == "needs_review"
    assert memory.get_shared(pid, "widget") is None
    approved = memory.review(pid, first["id"], approve=True, expected_version=0)
    assert approved["status"] == "accepted"
    second = memory.propose(pid, "other", "two", "widget", "A revised interpretation", (evidence,), 0)
    assert second["status"] == "conflict"
    with pytest.raises(MemoryConflict):
        memory.review(pid, second["id"], approve=True, expected_version=0)
    assert memory.review(pid, second["id"], approve=True, expected_version=1)["status"] == "accepted"
    assert [v["version"] for v in memory.history(pid, "widget")] == [1, 2]


def test_changed_evidence_marks_stale_even_with_same_metadata(workspace):
    memory, _, pid, root = workspace
    evidence = memory.evidence.capture(pid, "module.py", 1, 1)
    memory.propose(pid, "research", "one", "widget", "class Widget:", (evidence,), 0)
    path = root / "module.py"
    original_stat = path.stat()
    path.write_text("class Gadget:\n    pass\n", encoding="utf-8")
    os.utime(path, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    assert memory.get_shared(pid, "widget")["freshness"] == "stale"
    pending = memory.propose(pid, "research", "two", "other", "class Widget:", (evidence,), 0)
    assert pending["status"] == "needs_review"
    with pytest.raises(MemoryConflict):
        memory.review(pid, pending["id"], approve=True, expected_version=0)
    assert memory.review(pid, pending["id"], approve=False, expected_version=0)["status"] == "rejected"


def test_pending_review_cannot_silently_replace_a_newer_version(workspace):
    memory, _, pid, _ = workspace
    evidence = memory.evidence.capture(pid, "module.py", 1, 1)
    pending = memory.propose(pid, "research", "one", "widget", "Widget is a class", (evidence,), 0)
    memory.propose(pid, "other", "two", "widget", "class Widget:", (evidence,), 0)
    conflict = memory.review(pid, pending["id"], approve=True, expected_version=1)
    assert conflict["status"] == "conflict"
    assert memory.get_shared(pid, "widget")["version"] == 1
    assert memory.review(pid, pending["id"], approve=True, expected_version=1)["status"] == "accepted"
    assert memory.get_shared(pid, "widget")["version"] == 2


def test_private_scopes_and_compare_and_swap(workspace, tmp_path):
    memory, index, pid, _ = workspace
    other = tmp_path / "other"
    other.mkdir()
    other_id = index.register(other).id
    agent = memory.scoped(pid, "research")
    assert agent.put("notes", {"step": 1}, 0)["version"] == 1
    assert memory.scoped(pid, "review").get("notes") is None
    assert memory.scoped(other_id, "research").get("notes") is None
    with pytest.raises(MemoryConflict):
        agent.put("notes", "overwrite", 0)
    assert agent.put("notes", None, 1)["version"] == 2


def test_concurrent_proposals_do_not_lose_updates(workspace):
    memory, _, pid, _ = workspace
    evidence = memory.evidence.capture(pid, "module.py", 1, 1)

    def submit(key):
        return memory.propose(pid, "research", key, "widget", "class Widget:", (evidence,), 0)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, ["one", "two"]))
    assert sorted(p["status"] for p in results) == ["accepted", "conflict"]
    assert len(memory.history(pid, "widget")) == 1


def test_evidence_rejects_unindexed_sensitive_and_unsafe_paths(workspace):
    memory, _, pid, _ = workspace
    for path in ("../module.py", "/module.py", "a\\b", "C:/module.py"):
        with pytest.raises(ValueError):
            memory.evidence.capture(pid, path, 1, 1)
    with pytest.raises(EvidenceUnavailable):
        memory.evidence.capture(pid, ".env", 1, 1)
    with pytest.raises(EvidenceUnavailable):
        memory.evidence.capture(pid, "module.py", 99, 99)
    with pytest.raises(ValueError):
        Evidence("module.py", 1, 1, "invalid")


def test_orchestrator_supplies_agent_scoped_memory(workspace):
    _, index, pid, _ = workspace
    orchestrator = Orchestrator(index)

    class RememberingAgent:
        def execute(self, context):
            assert context.memory.get("seen") is None
            context.memory.put("seen", True, 0)
            return {"ok": True}

    orchestrator.agents["repository_inventory"] = RememberingAgent()
    rid = orchestrator.create(pid, "Widget")["id"]
    assert orchestrator.step(pid, rid)["tasks"][0]["status"] == "succeeded"
    assert orchestrator.memory.private_get(pid, "repository_inventory", "seen")["value"] is True
    assert orchestrator.memory.private_get(pid, "context_selection", "seen") is None


def test_memory_api_requires_authentication_and_review(workspace):
    _, index, pid, _ = workspace
    token = "test-token-for-memory-api-123456"
    headers = {"Authorization": "Bearer " + token}
    with TestClient(create_app(token=token, index=index), base_url="http://127.0.0.1") as client:
        base = f"/projects/{pid}/memory"
        assert client.get(base + "/proposals").status_code == 401
        response = client.post(base + "/evidence", headers=headers,
                               json={"path": "module.py", "start_line": 1, "end_line": 1})
        assert response.status_code == 200
        proposal = client.post(base + "/proposals", headers=headers, json={
            "agent": "research", "idempotency_key": "one", "key": "widget",
            "value": "Widget is a class", "evidence": [response.json()], "base_version": 0,
        })
        assert proposal.status_code == 201 and proposal.json()["status"] == "needs_review"
        proposal_id = proposal.json()["id"]
        review = client.post(base + f"/proposals/{proposal_id}/review", headers=headers,
                             json={"approve": True, "expected_version": 0})
        assert review.json()["status"] == "accepted"
        assert client.get(base + "/shared/widget", headers=headers).json()["version"] == 1
        assert len(client.get(base + "/shared/widget/history", headers=headers).json()) == 1
        assert client.get(base + "/shared", headers=headers).json() == [{"key": "widget", "version": 1}]
        assert client.get(base + "/events", headers=headers).json()[0]["event"] == "accepted"


def test_version_four_migration_preserves_projects(tmp_path):
    path = tmp_path / "v4.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA application_id = 1296583760")
        connection.execute("PRAGMA user_version = 4")
        connection.execute("CREATE TABLE projects (id INTEGER PRIMARY KEY, root TEXT UNIQUE, indexed_at_ns INTEGER)")
        connection.execute("CREATE TABLE task_runs (id INTEGER PRIMARY KEY)")
        connection.execute("INSERT INTO projects VALUES (1, 'existing', 123)")
    with Database(path).connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 8
        assert connection.execute("SELECT root FROM projects").fetchone()[0] == "existing"
        assert connection.execute("SELECT COUNT(*) FROM shared_memory").fetchone()[0] == 0
