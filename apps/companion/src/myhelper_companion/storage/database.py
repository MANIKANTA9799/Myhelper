from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import sys
from typing import Iterator


def default_data_directory() -> Path:
    """Return the per-user application data directory without creating it."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        configured = Path(os.environ.get("XDG_DATA_HOME", ""))
        base = configured if configured.is_absolute() else Path.home() / ".local" / "share"
    return base / "MyHelper"


_SCHEMA_VERSION = 8
_APPLICATION_ID = 0x4D484C50  # MHLP
_SCHEMA = (
    """CREATE TABLE projects (
        id INTEGER PRIMARY KEY,
        root TEXT NOT NULL UNIQUE,
        indexed_at_ns INTEGER
    )""",
    """CREATE TABLE files (
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        path TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        suffix TEXT NOT NULL,
        modified_time_ns INTEGER NOT NULL,
        PRIMARY KEY (project_id, path)
    )""",
)
_PROVIDER_SCHEMA = """CREATE TABLE provider_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    local_url TEXT NOT NULL,
    external_network_enabled INTEGER NOT NULL CHECK (external_network_enabled IN (0, 1))
)"""
_CONVERSATION_SCHEMA = (
    """CREATE TABLE conversations (
        id INTEGER PRIMARY KEY,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        revision INTEGER NOT NULL DEFAULT 0,
        created_at_ns INTEGER NOT NULL,
        updated_at_ns INTEGER NOT NULL
    )""",
    """CREATE TABLE messages (
        id INTEGER PRIMARY KEY,
        conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
        content TEXT NOT NULL,
        sources_json TEXT NOT NULL DEFAULT '[]',
        provider TEXT,
        model TEXT,
        created_at_ns INTEGER NOT NULL
    )""",
    """CREATE INDEX messages_conversation ON messages(conversation_id, id)""",
    """CREATE TABLE chat_drafts (
        id TEXT PRIMARY KEY,
        conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        revision INTEGER NOT NULL,
        settings_json TEXT NOT NULL,
        sources_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('pending', 'sending', 'completed', 'failed', 'discarded')),
        created_at_ns INTEGER NOT NULL
    )""",
)
_ORCHESTRATION_SCHEMA = (
    """CREATE TABLE task_runs (
        id INTEGER PRIMARY KEY,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        request TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'interrupted')),
        created_at_ns INTEGER NOT NULL,
        updated_at_ns INTEGER NOT NULL
    )""",
    """CREATE TABLE tasks (
        id INTEGER PRIMARY KEY,
        run_id INTEGER NOT NULL REFERENCES task_runs(id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        agent TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'succeeded', 'failed', 'interrupted')),
        attempt INTEGER NOT NULL DEFAULT 0,
        lease_token TEXT,
        heartbeat_at_ns INTEGER,
        lease_expires_ns INTEGER,
        result_json TEXT,
        error TEXT,
        UNIQUE (run_id, position)
    )""",
    """CREATE TABLE task_events (
        id INTEGER PRIMARY KEY,
        run_id INTEGER NOT NULL REFERENCES task_runs(id) ON DELETE CASCADE,
        task_id INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
        event TEXT NOT NULL,
        created_at_ns INTEGER NOT NULL
    )""",
    "CREATE INDEX task_runs_project ON task_runs(project_id, id)",
    "CREATE INDEX task_events_run ON task_events(run_id, id)",
)
_MEMORY_SCHEMA = (
    """CREATE TABLE agent_memory (
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        agent TEXT NOT NULL, key TEXT NOT NULL, value_json TEXT NOT NULL,
        version INTEGER NOT NULL, updated_at_ns INTEGER NOT NULL,
        PRIMARY KEY (project_id, agent, key)
    )""",
    """CREATE TABLE memory_proposals (
        id INTEGER PRIMARY KEY,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        agent TEXT NOT NULL, idempotency_key TEXT NOT NULL, request_hash TEXT NOT NULL,
        memory_key TEXT NOT NULL, value TEXT NOT NULL, evidence_json TEXT NOT NULL,
        base_version INTEGER NOT NULL, status TEXT NOT NULL
            CHECK (status IN ('accepted', 'needs_review', 'conflict', 'rejected')),
        reason TEXT NOT NULL, created_at_ns INTEGER NOT NULL, updated_at_ns INTEGER NOT NULL,
        UNIQUE (project_id, agent, idempotency_key)
    )""",
    """CREATE TABLE shared_memory (
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        key TEXT NOT NULL, value TEXT NOT NULL, evidence_json TEXT NOT NULL,
        version INTEGER NOT NULL, freshness TEXT NOT NULL CHECK (freshness IN ('fresh', 'stale')),
        updated_at_ns INTEGER NOT NULL, PRIMARY KEY (project_id, key)
    )""",
    """CREATE TABLE memory_versions (
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        key TEXT NOT NULL, version INTEGER NOT NULL, value TEXT NOT NULL,
        evidence_json TEXT NOT NULL, proposal_id INTEGER NOT NULL REFERENCES memory_proposals(id),
        created_at_ns INTEGER NOT NULL, PRIMARY KEY (project_id, key, version)
    )""",
    """CREATE TABLE memory_events (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        proposal_id INTEGER REFERENCES memory_proposals(id), memory_key TEXT NOT NULL,
        event TEXT NOT NULL, created_at_ns INTEGER NOT NULL
    )""",
    "CREATE INDEX memory_proposals_project ON memory_proposals(project_id, id)",
)
_SPECIALIST_SCHEMA = (
    "ALTER TABLE task_runs ADD COLUMN workflow TEXT NOT NULL DEFAULT 'repository_brief'",
    "ALTER TABLE task_runs ADD COLUMN min_context_length INTEGER",
    """CREATE TABLE agent_reviews (
        id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        attempt INTEGER NOT NULL, artifact_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')),
        reason TEXT NOT NULL, created_at_ns INTEGER NOT NULL, reviewed_at_ns INTEGER,
        UNIQUE(task_id, attempt)
    )""",
)
_EXECUTION_SCHEMA = (
    """CREATE TABLE execution_workspaces (
        id TEXT PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        run_id INTEGER NOT NULL REFERENCES task_runs(id), path TEXT NOT NULL,
        base_commit TEXT NOT NULL, patch TEXT NOT NULL, patch_sha256 TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('creating', 'ready', 'integrated', 'rolled_back', 'failed')),
        operation TEXT, removed INTEGER NOT NULL DEFAULT 0,
        before_json TEXT NOT NULL DEFAULT '{}', after_json TEXT NOT NULL DEFAULT '{}',
        created_at_ns INTEGER NOT NULL, updated_at_ns INTEGER NOT NULL
    )""",
    """CREATE TABLE execution_events (
        id INTEGER PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES execution_workspaces(id) ON DELETE CASCADE,
        event TEXT NOT NULL, detail_json TEXT NOT NULL, created_at_ns INTEGER NOT NULL
    )""",
    """CREATE TABLE execution_tests (
        id INTEGER PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES execution_workspaces(id) ON DELETE CASCADE,
        template TEXT NOT NULL, exit_code INTEGER, output TEXT NOT NULL, truncated INTEGER NOT NULL,
        timed_out INTEGER NOT NULL, created_at_ns INTEGER NOT NULL
    )""",
    "CREATE INDEX execution_project ON execution_workspaces(project_id, created_at_ns)",
)
_FAILURE_SCHEMA = """CREATE TABLE task_failures (
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    attempt INTEGER NOT NULL, message TEXT NOT NULL, created_at_ns INTEGER NOT NULL,
    PRIMARY KEY (task_id, attempt)
)"""


class DatabaseVersionError(RuntimeError):
    """The selected database cannot be used as a MyHelper index."""


class Database:
    def __init__(self, path: Path | None = None):
        self.path = (Path(path) if path is not None else default_data_directory() / "index.sqlite3")
        self.path = self.path.expanduser().resolve()

    @staticmethod
    def _initialize(connection: sqlite3.Connection) -> None:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        application_id = connection.execute("PRAGMA application_id").fetchone()[0]
        if version == _SCHEMA_VERSION:
            if application_id != _APPLICATION_ID:
                raise DatabaseVersionError("Database does not belong to MyHelper")
            return
        if version not in (0, 1, 2, 3, 4, 5, 6, 7):
            raise DatabaseVersionError(f"Unsupported database version {version}")
        if application_id not in (0, _APPLICATION_ID) or (version == 1 and application_id != _APPLICATION_ID):
            raise DatabaseVersionError("Database does not belong to MyHelper")

        connection.execute("BEGIN IMMEDIATE")
        try:
            # Another connection may have initialized the database while we waited.
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            application_id = connection.execute("PRAGMA application_id").fetchone()[0]
            if version == 0:
                if application_id not in (0, _APPLICATION_ID):
                    raise DatabaseVersionError("Database does not belong to MyHelper")
                existing = connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                ).fetchone()
                if existing:
                    raise DatabaseVersionError("Refusing to initialize an existing unversioned database")
                for statement in _SCHEMA:
                    connection.execute(statement)
                connection.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
            elif version not in (1, 2, 3, 4, 5, 6, 7, _SCHEMA_VERSION):
                raise DatabaseVersionError(f"Unsupported database version {version}")
            elif application_id != _APPLICATION_ID:
                raise DatabaseVersionError("Database does not belong to MyHelper")
            if version in (0, 1):
                connection.execute(_PROVIDER_SCHEMA)
            if version in (0, 1, 2):
                for statement in _CONVERSATION_SCHEMA:
                    connection.execute(statement)
            if version in (0, 1, 2, 3):
                for statement in _ORCHESTRATION_SCHEMA:
                    connection.execute(statement)
            if version in (0, 1, 2, 3, 4):
                for statement in _MEMORY_SCHEMA:
                    connection.execute(statement)
            if version in (0, 1, 2, 3, 4, 5):
                for statement in _SPECIALIST_SCHEMA:
                    connection.execute(statement)
            if version in (0, 1, 2, 3, 4, 5, 6):
                for statement in _EXECUTION_SCHEMA:
                    connection.execute(statement)
            if version in (0, 1, 2, 3, 4, 5, 6, 7):
                connection.execute(_FAILURE_SCHEMA)
                connection.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            self._initialize(connection)
            yield connection
        finally:
            connection.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
