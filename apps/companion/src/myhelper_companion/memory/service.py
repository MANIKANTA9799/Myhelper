import hashlib
import json
import re
import time

from myhelper_companion.memory.evidence import Evidence, EvidenceVerifier
from myhelper_companion.repository.indexer import RepositoryIndexer


class MemoryConflict(RuntimeError):
    pass


class MemoryNotFound(KeyError):
    pass


def _identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", value):
        raise ValueError("Invalid memory identifier")
    return value


def _json(value) -> str:
    result = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=False)
    if len(result.encode("utf-8")) > 64_000:
        raise ValueError("Memory value exceeds the size limit")
    return result


class MemoryCoordinator:
    """Orchestrator-owned authority for shared memory and scoped private storage."""

    def __init__(self, index: RepositoryIndexer):
        self.index = index
        self.database = index.database
        self.evidence = EvidenceVerifier(index)

    def _project(self, project_id: int) -> None:
        if self.index.get_registered(project_id) is None:
            raise MemoryNotFound("Project not found")

    @staticmethod
    def _event(connection, project_id, proposal_id, key, event, now):
        connection.execute(
            "INSERT INTO memory_events(project_id, proposal_id, memory_key, event, created_at_ns) "
            "VALUES (?, ?, ?, ?, ?)", (project_id, proposal_id, key, event, now),
        )

    @staticmethod
    def _version(connection, project_id, key) -> int:
        row = connection.execute(
            "SELECT version FROM shared_memory WHERE project_id = ? AND key = ?", (project_id, key),
        ).fetchone()
        return row[0] if row else 0

    def private_get(self, project_id: int, agent: str, key: str) -> dict | None:
        self._project(project_id)
        _identifier(agent), _identifier(key)
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT value_json, version, updated_at_ns FROM agent_memory "
                "WHERE project_id = ? AND agent = ? AND key = ?", (project_id, agent, key),
            ).fetchone()
        return None if row is None else {"value": json.loads(row["value_json"]), "version": row["version"],
                                         "updated_at_ns": str(row["updated_at_ns"])}

    def private_put(self, project_id: int, agent: str, key: str, value, expected_version: int) -> dict:
        self._project(project_id)
        _identifier(agent), _identifier(key)
        if expected_version < 0:
            raise ValueError("Version must be nonnegative")
        encoded = _json(value)
        now = time.time_ns()
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT version FROM agent_memory WHERE project_id = ? AND agent = ? AND key = ?",
                (project_id, agent, key),
            ).fetchone()
            version = row[0] if row else 0
            if version != expected_version:
                raise MemoryConflict("Private memory version changed")
            connection.execute("""
                INSERT INTO agent_memory(project_id, agent, key, value_json, version, updated_at_ns)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, agent, key) DO UPDATE SET
                    value_json = excluded.value_json, version = excluded.version,
                    updated_at_ns = excluded.updated_at_ns
            """, (project_id, agent, key, encoded, version + 1, now))
        return {"value": json.loads(encoded), "version": version + 1, "updated_at_ns": str(now)}

    @staticmethod
    def _proposal(row) -> dict:
        return {"id": row["id"], "project_id": row["project_id"], "agent": row["agent"],
                "key": row["memory_key"], "value": row["value"], "evidence": json.loads(row["evidence_json"]),
                "base_version": row["base_version"], "status": row["status"], "reason": row["reason"],
                "created_at_ns": str(row["created_at_ns"]), "updated_at_ns": str(row["updated_at_ns"])}

    @staticmethod
    def _require_proposal(connection, project_id, proposal_id):
        row = connection.execute(
            "SELECT * FROM memory_proposals WHERE project_id = ? AND id = ?", (project_id, proposal_id),
        ).fetchone()
        if row is None:
            raise MemoryNotFound("Proposal not found")
        return row

    def get_proposal(self, project_id: int, proposal_id: int) -> dict:
        with self.database.connect() as connection:
            return self._proposal(self._require_proposal(connection, project_id, proposal_id))

    def list_proposals(self, project_id: int) -> list[dict]:
        self._project(project_id)
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM memory_proposals WHERE project_id = ? ORDER BY id DESC LIMIT 200", (project_id,),
            ).fetchall()
        return [self._proposal(row) for row in rows]

    def _accept(self, connection, row, version: int, now: int) -> None:
        next_version = version + 1
        connection.execute("""
            INSERT INTO shared_memory(project_id, key, value, evidence_json, version, freshness, updated_at_ns)
            VALUES (?, ?, ?, ?, ?, 'fresh', ?)
            ON CONFLICT(project_id, key) DO UPDATE SET value = excluded.value,
                evidence_json = excluded.evidence_json, version = excluded.version,
                freshness = 'fresh', updated_at_ns = excluded.updated_at_ns
        """, (row["project_id"], row["memory_key"], row["value"], row["evidence_json"], next_version, now))
        connection.execute(
            "INSERT INTO memory_versions(project_id, key, version, value, evidence_json, proposal_id, created_at_ns) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (row["project_id"], row["memory_key"], next_version, row["value"], row["evidence_json"], row["id"], now),
        )
        connection.execute(
            "UPDATE memory_proposals SET status = 'accepted', updated_at_ns = ? WHERE id = ?", (now, row["id"]),
        )
        self._event(connection, row["project_id"], row["id"], row["memory_key"], "accepted", now)

    def propose(self, project_id: int, agent: str, idempotency_key: str, key: str, value: str,
                evidence: tuple[Evidence, ...], base_version: int) -> dict:
        self._project(project_id)
        _identifier(agent), _identifier(idempotency_key), _identifier(key)
        value = value.strip()
        if not value or len(value) > 4000 or not 1 <= len(evidence) <= 8 or base_version < 0:
            raise ValueError("Invalid memory proposal")
        encoded = _json([item.as_dict() for item in evidence])
        request_hash = hashlib.sha256(_json([key, value, json.loads(encoded), base_version]).encode()).hexdigest()
        # Filesystem verification happens outside the write transaction.
        valid, excerpt = self.evidence.verify(project_id, evidence)
        exact = valid and " ".join(value.split()) == excerpt
        with self.database.transaction() as connection:
            existing = connection.execute(
                "SELECT * FROM memory_proposals WHERE project_id = ? AND agent = ? AND idempotency_key = ?",
                (project_id, agent, idempotency_key),
            ).fetchone()
            if existing:
                if existing["request_hash"] != request_hash:
                    raise MemoryConflict("Idempotency key was used for a different proposal")
                return self._proposal(existing)
            version = self._version(connection, project_id, key)
            status = "conflict" if version != base_version else "accepted" if exact else "needs_review"
            reason = ("Version changed" if status == "conflict" else "Exact evidence match" if exact else
                      "Interpretation requires review" if valid else "Evidence changed or unavailable")
            now = time.time_ns()
            proposal_id = connection.execute("""
                INSERT INTO memory_proposals(project_id, agent, idempotency_key, request_hash,
                    memory_key, value, evidence_json, base_version, status, reason, created_at_ns, updated_at_ns)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (project_id, agent, idempotency_key, request_hash, key, value, encoded, base_version,
                  status, reason, now, now)).lastrowid
            self._event(connection, project_id, proposal_id, key, "proposed", now)
            row = self._require_proposal(connection, project_id, proposal_id)
            if status == "accepted":
                self._accept(connection, row, version, now)
            else:
                self._event(connection, project_id, proposal_id, key, status, now)
            return self._proposal(self._require_proposal(connection, project_id, proposal_id))

    def review(self, project_id: int, proposal_id: int, *, approve: bool, expected_version: int) -> dict:
        proposal = self.get_proposal(project_id, proposal_id)
        evidence = tuple(Evidence(**item) for item in proposal["evidence"])
        valid = self.evidence.verify(project_id, evidence)[0] if approve else False
        with self.database.transaction() as connection:
            row = self._require_proposal(connection, project_id, proposal_id)
            if row["status"] not in ("needs_review", "conflict"):
                raise MemoryConflict("Proposal is already resolved")
            version = self._version(connection, project_id, row["memory_key"])
            if version != expected_version:
                raise MemoryConflict("Shared memory version changed")
            now = time.time_ns()
            if approve:
                if row["status"] == "needs_review" and version != row["base_version"]:
                    connection.execute(
                        "UPDATE memory_proposals SET status = 'conflict', reason = 'Version changed', "
                        "updated_at_ns = ? WHERE id = ?", (now, proposal_id),
                    )
                    self._event(connection, project_id, proposal_id, row["memory_key"], "conflict", now)
                    return self._proposal(self._require_proposal(connection, project_id, proposal_id))
                if not valid:
                    raise MemoryConflict("Evidence changed or unavailable; submit a new proposal")
                if row["status"] == "conflict" and version == row["base_version"]:
                    raise MemoryConflict("Conflict state changed; submit a new proposal")
                connection.execute("UPDATE memory_proposals SET reason = 'Approved by user' WHERE id = ?",
                                   (proposal_id,))
                self._accept(connection, row, version, now)
            else:
                connection.execute(
                    "UPDATE memory_proposals SET status = 'rejected', reason = 'Rejected by user', "
                    "updated_at_ns = ? WHERE id = ?", (now, proposal_id),
                )
                self._event(connection, project_id, proposal_id, row["memory_key"], "rejected", now)
            return self._proposal(self._require_proposal(connection, project_id, proposal_id))

    def get_shared(self, project_id: int, key: str) -> dict | None:
        self._project(project_id)
        _identifier(key)
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM shared_memory WHERE project_id = ? AND key = ?", (project_id, key),
            ).fetchone()
        if row is None:
            return None
        evidence = tuple(Evidence(**item) for item in json.loads(row["evidence_json"]))
        valid = self.evidence.verify(project_id, evidence)[0]
        freshness = "fresh" if valid else "stale"
        with self.database.transaction() as connection:
            changed = connection.execute(
                "UPDATE shared_memory SET freshness = ? WHERE project_id = ? AND key = ? AND version = ?",
                (freshness, project_id, key, row["version"]),
            ).rowcount
            if not changed:
                raise MemoryConflict("Shared memory changed during verification")
            if freshness != row["freshness"]:
                self._event(connection, project_id, None, key, freshness, time.time_ns())
        return {"key": key, "value": row["value"], "evidence": [item.as_dict() for item in evidence],
                "version": row["version"], "freshness": freshness, "updated_at_ns": str(row["updated_at_ns"])}

    def shared_keys(self, project_id: int) -> list[dict]:
        self._project(project_id)
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT key, version FROM shared_memory WHERE project_id = ? ORDER BY key LIMIT 1000",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def events(self, project_id: int) -> list[dict]:
        self._project(project_id)
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT id, proposal_id, memory_key, event, created_at_ns FROM memory_events "
                "WHERE project_id = ? ORDER BY id DESC LIMIT 200", (project_id,),
            ).fetchall()
        return [{**dict(row), "created_at_ns": str(row["created_at_ns"])} for row in rows]

    def history(self, project_id: int, key: str) -> list[dict]:
        self._project(project_id)
        _identifier(key)
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM memory_versions WHERE project_id = ? AND key = ? ORDER BY version",
                (project_id, key),
            ).fetchall()
        return [{"version": row["version"], "value": row["value"], "evidence": json.loads(row["evidence_json"]),
                 "proposal_id": row["proposal_id"], "created_at_ns": str(row["created_at_ns"])} for row in rows]

    def scoped(self, project_id: int, agent: str) -> "AgentMemory":
        return AgentMemory(self, project_id, _identifier(agent))


class AgentMemory:
    """Project and agent scoped interface supplied to trusted agent code."""

    def __init__(self, coordinator: MemoryCoordinator, project_id: int, agent: str):
        self._coordinator, self._project_id, self._agent = coordinator, project_id, agent

    def get(self, key: str) -> dict | None:
        return self._coordinator.private_get(self._project_id, self._agent, key)

    def put(self, key: str, value, expected_version: int) -> dict:
        return self._coordinator.private_put(self._project_id, self._agent, key, value, expected_version)

    def shared(self, key: str) -> dict | None:
        return self._coordinator.get_shared(self._project_id, key)

    def shared_keys(self) -> list[dict]:
        return self._coordinator.shared_keys(self._project_id)

    def propose(self, idempotency_key: str, key: str, value: str,
                evidence: tuple[Evidence, ...], base_version: int) -> dict:
        return self._coordinator.propose(self._project_id, self._agent, idempotency_key, key, value,
                                         evidence, base_version)
