import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time

from fastapi.testclient import TestClient
import pytest

from myhelper_companion.api import create_app
from myhelper_companion.execution import ExecutionConflict, ExecutionService
from myhelper_companion.execution.process import process_environment, run_bounded
from myhelper_companion.orchestration import Orchestrator
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.storage.database import Database


PATCH = "--- a/module.py\n+++ b/module.py\n@@ -1,2 +1,2 @@\n class Widget:\n-    pass\n+    value = 1\n"


@pytest.fixture
def workspace(tmp_path):
    git = shutil.which("git")
    if not git:
        pytest.skip("Git is required")
    root = tmp_path / "repo"
    root.mkdir()
    def run_git(*args):
        subprocess.run([git, "-c", "core.hooksPath=" + os.devnull, "-c", "user.name=Test",
                        "-c", "user.email=test@example.invalid", *args], cwd=root,
                       env=process_environment(git=True), check=True, capture_output=True)
    run_git("init")
    (root / "module.py").write_text("class Widget:\n    pass\n", encoding="utf-8", newline="\n")
    (root / "test_module.py").write_text(
        "import unittest\nfrom module import Widget\n"
        "class TestWidget(unittest.TestCase):\n"
        "    def test_value(self):\n        self.assertEqual(Widget.value, 1)\n",
        encoding="utf-8", newline="\n",
    )
    run_git("add", ".")
    run_git("commit", "-m", "initial")
    index = RepositoryIndexer(Database(tmp_path / "data.sqlite3"))
    pid = index.register(root).id
    index.refresh(root)
    orchestrator = Orchestrator(index)
    rid = orchestrator.create(pid, "Widget", workflow="engineering")["id"]
    with index.database.transaction() as connection:
        connection.execute("UPDATE task_runs SET status = 'succeeded' WHERE id = ?", (rid,))
        connection.execute("UPDATE tasks SET status = 'succeeded', attempt = 1 WHERE run_id = ?", (rid,))
        task = connection.execute("SELECT id FROM tasks WHERE run_id = ? AND agent = 'coding'", (rid,)).fetchone()[0]
        connection.execute("""
            INSERT INTO agent_reviews(task_id, attempt, artifact_json, status, reason, created_at_ns)
            VALUES (?, 1, ?, 'approved', 'Patch proposal requires review', ?)
        """, (task, json.dumps({"role": "coding", "patch": PATCH}), time.time_ns()))
    service = ExecutionService(index, workspace_root=tmp_path / "worktrees")
    return service, pid, rid, root, index


def test_isolate_test_integrate_and_rollback(workspace):
    service, pid, rid, root, _ = workspace
    with pytest.raises(ExecutionConflict):
        service.create(pid, rid, approve=False)
    run = service.create(pid, rid, approve=True)
    wid = run["id"]
    assert run["status"] == "ready"
    assert "pass" in (root / "module.py").read_text(encoding="utf-8")
    assert "value = 1" in (Path(run["path"]) / "module.py").read_text(encoding="utf-8")
    tested = service.test(pid, wid, template="unittest", approve=True)
    assert tested["tests"][-1]["exit_code"] == 0
    preview = service.preview(pid, wid)
    assert preview["conflicts"] == []
    with pytest.raises(ExecutionConflict):
        service.integrate(pid, wid, approve=False, approval_hash=preview["approval_hash"])
    integrated = service.integrate(pid, wid, approve=True, approval_hash=preview["approval_hash"])
    assert integrated["status"] == "integrated"
    assert "value = 1" in (root / "module.py").read_text(encoding="utf-8")
    rollback = service.preview(pid, wid)
    assert rollback["action"] == "rollback"
    assert service.rollback(pid, wid, approve=True, approval_hash=rollback["approval_hash"])["status"] == "rolled_back"
    assert "pass" in (root / "module.py").read_text(encoding="utf-8")
    assert service.cleanup(pid, wid, approve_discard=True)["removed"]
    assert not Path(run["path"]).exists()


def test_identical_coding_and_testing_patches_are_applied_once(workspace):
    service, pid, rid, root, index = workspace
    with index.database.transaction() as connection:
        task = connection.execute(
            "SELECT id FROM tasks WHERE run_id = ? AND agent = 'testing'", (rid,)
        ).fetchone()[0]
        connection.execute("""
            INSERT INTO agent_reviews(task_id, attempt, artifact_json, status, reason, created_at_ns)
            VALUES (?, 1, ?, 'approved', 'Patch proposal requires review', ?)
        """, (task, json.dumps({"role": "testing", "patch": PATCH}), time.time_ns()))
    run = service.create(pid, rid, approve=True)
    assert run["status"] == "ready"
    assert "value = 1" in (Path(run["path"]) / "module.py").read_text(encoding="utf-8")
    assert "pass" in (root / "module.py").read_text(encoding="utf-8")
    service.cleanup(pid, run["id"], approve_discard=True)


def test_different_approved_patches_for_same_path_are_rejected(workspace):
    service, pid, rid, root, index = workspace
    with index.database.transaction() as connection:
        task = connection.execute(
            "SELECT id FROM tasks WHERE run_id = ? AND agent = 'testing'", (rid,)
        ).fetchone()[0]
        connection.execute("""
            INSERT INTO agent_reviews(task_id, attempt, artifact_json, status, reason, created_at_ns)
            VALUES (?, 1, ?, 'approved', 'Patch proposal requires review', ?)
        """, (task, json.dumps({"role": "testing", "patch": PATCH.replace("value = 1", "value = 2")}), time.time_ns()))
    with pytest.raises(ExecutionConflict, match="overlap"):
        service.create(pid, rid, approve=True)
    assert "pass" in (root / "module.py").read_text(encoding="utf-8")


def test_conflicts_preserve_user_changes_and_reject_wrong_approval(workspace):
    service, pid, rid, root, _ = workspace
    wid = service.create(pid, rid, approve=True)["id"]
    preview = service.preview(pid, wid)
    (root / "module.py").write_text("user changes\n", encoding="utf-8")
    assert service.preview(pid, wid)["conflicts"] == ["module.py"]
    with pytest.raises(ExecutionConflict):
        service.integrate(pid, wid, approve=True, approval_hash=preview["approval_hash"])
    assert (root / "module.py").read_text(encoding="utf-8") == "user changes\n"
    assert service.get(pid, wid)["operation"] is None
    with pytest.raises(ExecutionConflict):
        service.integrate(pid, wid, approve=True, approval_hash="0" * 64)
    service.cleanup(pid, wid, approve_discard=True)


def test_rollback_does_not_overwrite_later_edits(workspace):
    service, pid, rid, root, _ = workspace
    wid = service.create(pid, rid, approve=True)["id"]
    preview = service.preview(pid, wid)
    service.integrate(pid, wid, approve=True, approval_hash=preview["approval_hash"])
    rollback = service.preview(pid, wid)
    (root / "module.py").write_text("later edit\n", encoding="utf-8")
    with pytest.raises(ExecutionConflict):
        service.rollback(pid, wid, approve=True, approval_hash=rollback["approval_hash"])
    assert (root / "module.py").read_text(encoding="utf-8") == "later edit\n"
    service.cleanup(pid, wid, approve_discard=True)


def test_staged_changes_block_integration_even_if_file_matches_base(workspace):
    service, pid, rid, root, _ = workspace
    wid = service.create(pid, rid, approve=True)["id"]
    source = root / "module.py"
    original = source.read_bytes()
    source.write_text("class Widget:\n    value = 99\n", encoding="utf-8")
    subprocess.run([service.git, "add", "module.py"], cwd=root,
                   env=process_environment(git=True), check=True, capture_output=True)
    source.write_bytes(original)
    preview = service.preview(pid, wid)
    assert preview["conflicts"] == ["module.py"]
    with pytest.raises(ExecutionConflict):
        service.integrate(pid, wid, approve=True, approval_hash=preview["approval_hash"])
    assert source.read_bytes() == original
    service.cleanup(pid, wid, approve_discard=True)


def test_new_file_integration_and_rollback(workspace):
    service, pid, rid, root, index = workspace
    patch = "--- /dev/null\n+++ b/new_file.py\n@@ -0,0 +1,1 @@\n+value = 1\n"
    with index.database.transaction() as connection:
        connection.execute("UPDATE agent_reviews SET artifact_json = ?",
                           (json.dumps({"role": "coding", "patch": patch}),))
    wid = service.create(pid, rid, approve=True)["id"]
    preview = service.preview(pid, wid)
    service.integrate(pid, wid, approve=True, approval_hash=preview["approval_hash"])
    assert (root / "new_file.py").read_text(encoding="utf-8").strip() == "value = 1"
    preview = service.preview(pid, wid)
    service.rollback(pid, wid, approve=True, approval_hash=preview["approval_hash"])
    assert not (root / "new_file.py").exists()
    service.cleanup(pid, wid, approve_discard=True)


def test_workspace_drift_is_reported_and_blocks_tests(workspace):
    service, pid, rid, _, _ = workspace
    run = service.create(pid, rid, approve=True)
    path = Path(run["path"])
    (path / "extra.py").write_text("unreviewed = True\n", encoding="utf-8")
    changes = service.changes(pid, run["id"])
    assert not changes["matches_approved"]
    assert any(c["path"] == "extra.py" and not c["approved"] for c in changes["changes"])
    with pytest.raises(ExecutionConflict):
        service.test(pid, run["id"], template="unittest", approve=True)
    service.cleanup(pid, run["id"], approve_discard=True)


def test_patch_cannot_shift_to_a_different_line_in_head(workspace):
    service, pid, rid, root, index = workspace
    shifted = PATCH.replace("-1,2 +1,2", "-2,2 +2,2")
    with index.database.transaction() as connection:
        connection.execute("UPDATE agent_reviews SET artifact_json = ?",
                           (json.dumps({"role": "coding", "patch": shifted}),))
    with pytest.raises(ExecutionConflict):
        service.create(pid, rid, approve=True)
    failed = service.list_workspaces(pid)[0]
    assert failed["status"] == "failed"
    assert "pass" in (root / "module.py").read_text(encoding="utf-8")
    service.cleanup(pid, failed["id"], approve_discard=True)


def test_templates_approval_and_api(workspace):
    service, pid, rid, _, index = workspace
    wid = service.create(pid, rid, approve=True)["id"]
    with pytest.raises(ExecutionConflict):
        service.test(pid, wid, template="unittest", approve=False)
    with pytest.raises(ExecutionConflict):
        service.test(pid, wid, template="arbitrary", approve=True)
    token = "test-token-execution-api-123456789"
    headers = {"Authorization": "Bearer " + token}
    with TestClient(create_app(token=token, index=index), base_url="http://127.0.0.1") as client:
        base = f"/projects/{pid}/executions"
        assert client.get(base).status_code == 401
        assert client.get(base + "/" + wid, headers=headers).status_code == 200
        assert client.post(base + "/" + wid + "/test", headers=headers,
                           json={"template": "arbitrary", "approve": True}).status_code == 422
    service.cleanup(pid, wid, approve_discard=True)


def test_bounded_process_limits():
    result = run_bounded([sys.executable, "-c", "print('x' * 100000)"], Path.cwd(),
                         timeout=10, output_limit=1024)
    assert result.truncated and len(result.output) <= 1024
    result = run_bounded([sys.executable, "-c", "import time; time.sleep(10)"], Path.cwd(),
                         timeout=0.2, output_limit=1024)
    assert result.timed_out


def test_version_six_migration_preserves_runs(tmp_path):
    path = tmp_path / "v6.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA application_id = 1296583760")
        connection.execute("PRAGMA user_version = 6")
        connection.execute("CREATE TABLE task_runs (id INTEGER PRIMARY KEY)")
        connection.execute("INSERT INTO task_runs VALUES (1)")
    with Database(path).connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 8
        assert connection.execute("SELECT id FROM task_runs").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM execution_workspaces").fetchone()[0] == 0
