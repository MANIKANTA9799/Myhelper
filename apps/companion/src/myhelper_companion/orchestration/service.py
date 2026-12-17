import json
from pathlib import Path
import sqlite3
import threading
import time
from typing import Callable
import uuid

from myhelper_companion.memory import MemoryCoordinator
from myhelper_companion.llm.config import ProviderSettingsStore
from myhelper_companion.llm.manager import ProviderManager
from myhelper_companion.orchestration.agents import (
    Agent, AgentContext, ContextSelectionAgent, RepositoryInventoryAgent,
)
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.orchestration.specialist_outputs import SPECIALIST_ROLES
from myhelper_companion.orchestration.specialists import SpecialistService


class RunNotFound(KeyError):
    pass


class RunConflict(RuntimeError):
    pass


class LeaseLost(RunConflict):
    pass


_TEMPLATE = ("repository_inventory", "context_selection")


class Orchestrator:
    """Durable, sequential execution of read-only agent tasks."""

    def __init__(
        self, index: RepositoryIndexer, *, agents: dict[str, Agent] | None = None,
        lease_seconds: float = 30, clock: Callable[[], int] = time.time_ns,
        providers: ProviderManager | None = None,
    ):
        if lease_seconds <= 0:
            raise ValueError("Lease must be positive")
        self.index = index
        self.database = index.database
        self.memory = MemoryCoordinator(index)
        self.specialists = SpecialistService(self, providers or ProviderManager(ProviderSettingsStore(index.database)))
        self.agents = agents if agents is not None else {
            "repository_inventory": RepositoryInventoryAgent(index),
            "context_selection": ContextSelectionAgent(index),
        }
        self.lease_ns = int(lease_seconds * 1_000_000_000)
        self.clock = clock

    @staticmethod
    def _event(connection, run_id: int, task_id: int | None, event: str, now: int) -> None:
        connection.execute(
            "INSERT INTO task_events(run_id, task_id, event, created_at_ns) VALUES (?, ?, ?, ?)",
            (run_id, task_id, event, now),
        )

    @staticmethod
    def _require_run(connection, project_id: int, run_id: int):
        row = connection.execute(
            "SELECT * FROM task_runs WHERE id = ? AND project_id = ?", (run_id, project_id)
        ).fetchone()
        if row is None:
            raise RunNotFound("Run not found")
        return row

    def create(self, project_id: int, request: str, *, workflow: str = "repository_brief",
               min_context_length: int | None = None) -> dict:
        request = request.strip()
        if not request or len(request) > 4000:
            raise ValueError("Request must contain 1 to 4000 characters")
        project = self.index.get_registered(project_id)
        if project is None:
            raise RunNotFound("Project not found")
        if project.indexed_at_ns is None:
            raise RunConflict("Index the project first")
        if workflow not in ("repository_brief", "engineering"):
            raise ValueError("Unknown workflow")
        if min_context_length is not None and (workflow != "engineering" or not 1 <= min_context_length <= 10_000_000):
            raise ValueError("Invalid context length requirement")
        template = _TEMPLATE if workflow == "repository_brief" else SPECIALIST_ROLES
        if workflow == "repository_brief" and any(name not in self.agents for name in template):
            raise RunConflict("A required agent is unavailable")
        now = self.clock()
        with self.database.transaction() as connection:
            run_id = connection.execute(
                "INSERT INTO task_runs(project_id, request, status, created_at_ns, updated_at_ns, workflow, min_context_length) "
                "VALUES (?, ?, 'queued', ?, ?, ?, ?)", (project_id, request, now, now, workflow, min_context_length),
            ).lastrowid
            for position, agent in enumerate(template):
                connection.execute(
                    "INSERT INTO tasks(run_id, position, agent, status) VALUES (?, ?, ?, 'pending')",
                    (run_id, position, agent),
                )
            self._event(connection, run_id, None, "created", now)
        return self.get(project_id, run_id)

    def list_runs(self, project_id: int) -> list[dict]:
        if self.index.get_registered(project_id) is None:
            raise RunNotFound("Project not found")
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT id, project_id, request, status, workflow, updated_at_ns FROM task_runs "
                "WHERE project_id = ? ORDER BY updated_at_ns DESC, id DESC LIMIT 200", (project_id,),
            ).fetchall()
        return [{**dict(row), "updated_at_ns": str(row["updated_at_ns"])} for row in rows]

    def get(self, project_id: int, run_id: int) -> dict:
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            try:
                run = self._require_run(connection, project_id, run_id)
                tasks = connection.execute(
                    "SELECT id, position, agent, status, attempt, heartbeat_at_ns, result_json, error "
                    "FROM tasks WHERE run_id = ? ORDER BY position", (run_id,),
                ).fetchall()
                failures = connection.execute(
                    "SELECT f.task_id, f.attempt, f.message, f.created_at_ns FROM task_failures f "
                    "JOIN tasks t ON t.id = f.task_id WHERE t.run_id = ? ORDER BY f.attempt", (run_id,),
                ).fetchall()
                events = connection.execute(
                    "SELECT task_id, event, created_at_ns FROM task_events WHERE run_id = ? ORDER BY id",
                    (run_id,),
                ).fetchall()
                reviews = connection.execute(
                    "SELECT r.id, r.task_id, r.attempt, r.status, r.reason, r.artifact_json FROM agent_reviews r "
                    "JOIN tasks t ON t.id = r.task_id WHERE t.run_id = ? ORDER BY r.id", (run_id,),
                ).fetchall()
                return {
                    "id": run["id"], "project_id": project_id, "request": run["request"],
                    "status": run["status"], "created_at_ns": str(run["created_at_ns"]),
                    "workflow": run["workflow"], "min_context_length": run["min_context_length"],
                    "updated_at_ns": str(run["updated_at_ns"]),
                    "tasks": [{
                        "id": t["id"], "position": t["position"], "agent": t["agent"],
                        "status": t["status"], "attempt": t["attempt"], "error": t["error"],
                        "failures": [{"attempt": f["attempt"], "message": f["message"],
                                      "created_at_ns": str(f["created_at_ns"])}
                                     for f in failures if f["task_id"] == t["id"]],
                        "heartbeat_at_ns": str(t["heartbeat_at_ns"]) if t["heartbeat_at_ns"] else None,
                        "result": json.loads(t["result_json"]) if t["result_json"] else None,
                    } for t in tasks],
                    "events": [{**dict(e), "created_at_ns": str(e["created_at_ns"])} for e in events],
                    "reviews": [{**{k: r[k] for k in ("id", "task_id", "attempt", "status", "reason")},
                                 "artifact": json.loads(r["artifact_json"])} for r in reviews],
                }
            finally:
                connection.rollback()

    def recover(self, project_id: int, run_id: int) -> dict:
        with self.database.transaction() as connection:
            now = self.clock()
            self._require_run(connection, project_id, run_id)
            expired = connection.execute(
                "SELECT id FROM tasks WHERE run_id = ? AND status = 'running' AND lease_expires_ns <= ?",
                (run_id, now),
            ).fetchall()
            for task in expired:
                connection.execute(
                    "UPDATE tasks SET status = 'interrupted', lease_token = NULL, lease_expires_ns = NULL, "
                    "error = 'Worker lease expired' WHERE id = ?", (task["id"],),
                )
                connection.execute(
                    "UPDATE task_runs SET status = 'interrupted', updated_at_ns = ? WHERE id = ?", (now, run_id),
                )
                self._event(connection, run_id, task["id"], "interrupted", now)
        return self.get(project_id, run_id)

    def retry(self, project_id: int, run_id: int) -> dict:
        now = self.clock()
        with self.database.transaction() as connection:
            run = self._require_run(connection, project_id, run_id)
            if run["status"] not in ("failed", "interrupted"):
                raise RunConflict("Only failed or interrupted runs can be retried")
            task = connection.execute(
                "SELECT id, attempt, error FROM tasks WHERE run_id = ? AND status IN ('failed', 'interrupted')", (run_id,),
            ).fetchone()
            if task is None:
                raise RunConflict("No task to retry")
            if task["error"]:
                connection.execute("INSERT OR IGNORE INTO task_failures VALUES (?, ?, ?, ?)",
                                   (task["id"], task["attempt"], task["error"], now))
            connection.execute(
                "UPDATE tasks SET status = 'pending', error = NULL, result_json = NULL, "
                "lease_token = NULL, lease_expires_ns = NULL, heartbeat_at_ns = NULL WHERE id = ?", (task["id"],),
            )
            connection.execute(
                "UPDATE task_runs SET status = 'queued', updated_at_ns = ? WHERE id = ?", (now, run_id),
            )
            self._event(connection, run_id, task["id"], "retry_requested", now)
        return self.get(project_id, run_id)

    def _claim(self, project_id: int, run_id: int, *, specialist_task_id: int | None = None,
               specialist_attempt: int | None = None
               ) -> tuple[str, str, AgentContext] | None:
        with self.database.transaction() as connection:
            now = self.clock()
            run = self._require_run(connection, project_id, run_id)
            if run["status"] == "succeeded":
                return None
            if run["status"] != "queued":
                raise RunConflict("Run is busy or requires an explicit retry")
            if (run["workflow"] == "engineering") != (specialist_task_id is not None):
                raise RunConflict("Engineering tasks require a prepared specialist request")
            if connection.execute(
                "SELECT 1 FROM agent_reviews r JOIN tasks t ON t.id = r.task_id "
                "WHERE t.run_id = ? AND r.status = 'pending' LIMIT 1", (run_id,),
            ).fetchone():
                raise RunConflict("Human review is required")
            task = connection.execute(
                "SELECT * FROM tasks WHERE run_id = ? AND status = 'pending' ORDER BY position LIMIT 1", (run_id,),
            ).fetchone()
            if task is None:
                raise RunConflict("No pending task")
            if specialist_task_id is not None and task["id"] != specialist_task_id:
                raise RunConflict("Prepared task is no longer current")
            if specialist_attempt is not None and task["attempt"] != specialist_attempt:
                raise RunConflict("Prepared task attempt is no longer current")
            prior = connection.execute(
                "SELECT status, result_json FROM tasks WHERE run_id = ? AND position < ? ORDER BY position",
                (run_id, task["position"]),
            ).fetchall()
            if any(t["status"] != "succeeded" for t in prior):
                raise RunConflict("Preceding task has not completed")
            root = connection.execute("SELECT root FROM projects WHERE id = ?", (project_id,)).fetchone()[0]
            token = uuid.uuid4().hex
            connection.execute(
                "UPDATE tasks SET status = 'running', attempt = attempt + 1, lease_token = ?, "
                "heartbeat_at_ns = ?, lease_expires_ns = ? WHERE id = ?",
                (token, now, now + self.lease_ns, task["id"]),
            )
            connection.execute(
                "UPDATE task_runs SET status = 'running', updated_at_ns = ? WHERE id = ?", (now, run_id),
            )
            self._event(connection, run_id, task["id"], "started", now)
            context = AgentContext(project_id, Path(root), run["request"], task["id"],
                                   tuple(json.loads(t["result_json"]) for t in prior),
                                   self.memory.scoped(project_id, task["agent"]))
            return token, task["agent"], context

    def _heartbeat(self, task_id: int, token: str) -> bool:
        with self.database.transaction() as connection:
            now = self.clock()
            return connection.execute(
                "UPDATE tasks SET heartbeat_at_ns = ?, lease_expires_ns = ? "
                "WHERE id = ? AND status = 'running' AND lease_token = ? AND lease_expires_ns > ?",
                (now, now + self.lease_ns, task_id, token, now),
            ).rowcount == 1

    def _heartbeat_loop(self, task_id: int, token: str, stop: threading.Event) -> None:
        while not stop.wait(self.lease_ns / 3_000_000_000):
            try:
                if not self._heartbeat(task_id, token):
                    return
            except sqlite3.Error:
                # The lease expires if the database remains unavailable.
                continue

    def _finish(self, project_id: int, run_id: int, task_id: int, token: str,
                result: str | None, error: str | None, review_reason: str | None = None) -> None:
        with self.database.transaction() as connection:
            now = self.clock()
            changed = connection.execute(
                "UPDATE tasks SET status = ?, result_json = ?, error = ?, lease_token = NULL, lease_expires_ns = NULL "
                "WHERE id = ? AND run_id = ? AND status = 'running' AND lease_token = ? AND lease_expires_ns > ?",
                ("failed" if error else "succeeded", result, error, task_id, run_id, token, now),
            ).rowcount
            if changed:
                if error:
                    attempt = connection.execute("SELECT attempt FROM tasks WHERE id = ?", (task_id,)).fetchone()[0]
                    connection.execute("INSERT OR IGNORE INTO task_failures VALUES (?, ?, ?, ?)",
                                       (task_id, attempt, error, now))
                pending = connection.execute(
                    "SELECT 1 FROM tasks WHERE run_id = ? AND status = 'pending' LIMIT 1", (run_id,),
                ).fetchone()
                if review_reason and not error:
                    attempt = connection.execute("SELECT attempt FROM tasks WHERE id = ?", (task_id,)).fetchone()[0]
                    connection.execute(
                        "INSERT INTO agent_reviews(task_id, attempt, artifact_json, status, reason, created_at_ns) "
                        "VALUES (?, ?, ?, 'pending', ?, ?)", (task_id, attempt, result, review_reason, now),
                    )
                    self._event(connection, run_id, task_id, "review_requested", now)
                status = "failed" if error else "queued" if pending or review_reason else "succeeded"
                connection.execute(
                    "UPDATE task_runs SET status = ?, updated_at_ns = ? WHERE id = ?", (status, now, run_id),
                )
                self._event(connection, run_id, task_id, "failed" if error else "succeeded", now)
        if not changed:
            self.recover(project_id, run_id)
            raise LeaseLost("Worker no longer owns the task")

    def step(self, project_id: int, run_id: int) -> dict:
        self.recover(project_id, run_id)
        claim = self._claim(project_id, run_id)
        if claim is None:
            return self.get(project_id, run_id)
        token, name, context = claim
        stop = threading.Event()
        heartbeat = threading.Thread(target=self._heartbeat_loop, args=(context.task_id, token, stop), daemon=True)
        heartbeat.start()
        result = None
        error = None
        try:
            output = self.agents[name].execute(context)
            if not isinstance(output, dict):
                raise ValueError("Agent result must be an object")
            result = json.dumps(output, allow_nan=False)
            if len(result) > 64_000:
                raise ValueError("Agent result exceeds the limit")
        except Exception as exc:
            result = None
            error = "Agent failed: " + type(exc).__name__
        finally:
            stop.set()
            heartbeat.join()
        self._finish(project_id, run_id, context.task_id, token, result, error)
        return self.get(project_id, run_id)

    def execute(self, project_id: int, run_id: int) -> dict:
        while True:
            run = self.step(project_id, run_id)
            if run["status"] != "queued":
                return run

    def review(self, project_id: int, run_id: int, review_id: int, *, approve: bool) -> dict:
        with self.database.transaction() as connection:
            now = self.clock()
            run = self._require_run(connection, project_id, run_id)
            review = connection.execute(
                "SELECT r.*, t.attempt AS current_attempt FROM agent_reviews r "
                "JOIN tasks t ON t.id = r.task_id WHERE r.id = ? AND t.run_id = ?", (review_id, run_id),
            ).fetchone()
            if review is None:
                raise RunNotFound("Review not found")
            if review["status"] != "pending" or review["attempt"] != review["current_attempt"] or run["status"] != "queued":
                raise RunConflict("Review is no longer pending")
            connection.execute(
                "UPDATE agent_reviews SET status = ?, reviewed_at_ns = ? WHERE id = ?",
                ("approved" if approve else "rejected", now, review_id),
            )
            if not approve:
                warnings = json.loads(review["artifact_json"]).get("quality_warnings", [])
                message = "Rejected by user" + (". " + " ".join(warnings) if warnings else "")
                connection.execute("UPDATE tasks SET status = 'failed', error = ? WHERE id = ?",
                                   (message, review["task_id"]))
                status = "failed"
            else:
                pending = connection.execute(
                    "SELECT 1 FROM tasks WHERE run_id = ? AND status = 'pending' LIMIT 1", (run_id,),
                ).fetchone()
                status = "queued" if pending else "succeeded"
            connection.execute("UPDATE task_runs SET status = ?, updated_at_ns = ? WHERE id = ?", (status, now, run_id))
            self._event(connection, run_id, review["task_id"], "review_approved" if approve else "review_rejected", now)
        return self.get(project_id, run_id)
