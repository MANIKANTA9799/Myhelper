from dataclasses import dataclass
import os
from pathlib import Path
import time
from typing import Iterator

from myhelper_companion.repository.scanner import FileEntry, RepositoryScanner, ScanConfig
from myhelper_companion.storage.database import Database


@dataclass(frozen=True)
class IndexResult:
    root: str
    added: int
    updated: int
    unchanged: int
    removed: int
    indexed_at_ns: int


@dataclass(frozen=True)
class ProjectIndex:
    root: str
    indexed_at_ns: int
    file_count: int


@dataclass(frozen=True)
class RegisteredProject:
    id: int
    root: str
    indexed_at_ns: int | None
    file_count: int


class ProjectRootChangedError(RuntimeError):
    """A registered root no longer resolves to its original location."""


_PROJECT_SELECT = """
    SELECT p.id, p.root, p.indexed_at_ns,
        (SELECT COUNT(*) FROM files f WHERE f.project_id = p.id) AS file_count
    FROM projects p
"""


def _registered(row) -> RegisteredProject:
    return RegisteredProject(row["id"], row["root"], row["indexed_at_ns"], row["file_count"])


def _root_key(root: Path) -> str:
    return os.path.normcase(str(Path(root).expanduser().resolve()))


class RepositoryIndexer:
    def __init__(self, database: Database | None = None, config: ScanConfig | None = None):
        self.database = database if database is not None else Database()
        self.config = config if config is not None else ScanConfig()

    def register(self, root: Path) -> RegisteredProject:
        root = Path(root)
        if not root.is_absolute():
            raise ValueError("project root must be an absolute path")
        scanner = RepositoryScanner(root, self.config)
        key = _root_key(scanner.root)
        with self.database.transaction() as connection:
            connection.execute(
                "INSERT INTO projects(root) VALUES (?) ON CONFLICT(root) DO NOTHING", (key,)
            )
            row = connection.execute(_PROJECT_SELECT + " WHERE p.root = ?", (key,)).fetchone()
            return _registered(row)

    def get_registered(self, project_id: int) -> RegisteredProject | None:
        with self.database.connect() as connection:
            row = connection.execute(_PROJECT_SELECT + " WHERE p.id = ?", (project_id,)).fetchone()
        return _registered(row) if row is not None else None

    def list_registered(self, *, limit: int = 100, offset: int = 0) -> list[RegisteredProject]:
        if not 1 <= limit <= 1000 or offset < 0:
            raise ValueError("invalid project pagination")
        with self.database.connect() as connection:
            rows = connection.execute(
                _PROJECT_SELECT + " ORDER BY p.id LIMIT ? OFFSET ?", (limit, offset)
            ).fetchall()
        return [_registered(row) for row in rows]

    def refresh(self, root: Path, *, expected_root: Path | None = None) -> IndexResult:
        scanner = RepositoryScanner(root, self.config)
        if expected_root is not None and os.path.normcase(str(scanner.root)) != os.path.normcase(str(expected_root)):
            raise ProjectRootChangedError("Registered project root has changed")
        key = _root_key(scanner.root)
        # A custom database may live inside the project. Never index its own files.
        database_files = {
            os.path.normcase(str(self.database.path) + suffix)
            for suffix in ("", "-journal", "-wal", "-shm")
        }

        def rows() -> Iterator[tuple[str, int, str, int]]:
            for entry in scanner.scan(strict=True):
                absolute = os.path.normcase(str(scanner.root / entry.path))
                if absolute not in database_files:
                    yield entry.path, entry.size_bytes, entry.suffix, entry.modified_time_ns

        # The staging table is local to this connection. A failed scan rolls back
        # the entire refresh, including any new project record.
        with self.database.transaction() as connection:
            connection.execute(
                "INSERT INTO projects(root) VALUES (?) ON CONFLICT(root) DO NOTHING", (key,)
            )
            project_id = connection.execute(
                "SELECT id FROM projects WHERE root = ?", (key,)
            ).fetchone()[0]
            connection.execute("""CREATE TEMP TABLE discovered (
                path TEXT PRIMARY KEY,
                size_bytes INTEGER NOT NULL,
                suffix TEXT NOT NULL,
                modified_time_ns INTEGER NOT NULL
            )""")
            connection.executemany(
                "INSERT INTO discovered VALUES (?, ?, ?, ?)", rows()
            )
            counts = connection.execute("""
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN f.path IS NULL THEN 1 ELSE 0 END), 0) AS added,
                    COALESCE(SUM(CASE WHEN f.path IS NOT NULL AND
                        (f.size_bytes != d.size_bytes OR f.suffix != d.suffix OR
                         f.modified_time_ns != d.modified_time_ns)
                        THEN 1 ELSE 0 END), 0) AS updated
                FROM discovered d
                LEFT JOIN files f ON f.project_id = ? AND f.path = d.path
            """, (project_id,)).fetchone()
            connection.execute("""
                INSERT INTO files(project_id, path, size_bytes, suffix, modified_time_ns)
                SELECT ?, path, size_bytes, suffix, modified_time_ns FROM discovered WHERE 1
                ON CONFLICT(project_id, path) DO UPDATE SET
                    size_bytes = excluded.size_bytes,
                    suffix = excluded.suffix,
                    modified_time_ns = excluded.modified_time_ns
                WHERE files.size_bytes != excluded.size_bytes OR files.suffix != excluded.suffix
                   OR files.modified_time_ns != excluded.modified_time_ns
            """, (project_id,))
            removed = connection.execute("""
                DELETE FROM files WHERE project_id = ?
                AND NOT EXISTS (SELECT 1 FROM discovered WHERE discovered.path = files.path)
            """, (project_id,)).rowcount
            indexed_at = time.time_ns()
            connection.execute(
                "UPDATE projects SET indexed_at_ns = ? WHERE id = ?", (indexed_at, project_id)
            )
            return IndexResult(
                root=key, added=counts["added"], updated=counts["updated"],
                unchanged=counts["total"] - counts["added"] - counts["updated"],
                removed=removed, indexed_at_ns=indexed_at,
            )

    def get_project(self, root: Path) -> ProjectIndex | None:
        with self.database.connect() as connection:
            row = connection.execute("""
                SELECT p.root, p.indexed_at_ns, COUNT(f.path) AS file_count
                FROM projects p LEFT JOIN files f ON f.project_id = p.id
                WHERE p.root = ? GROUP BY p.id
            """, (_root_key(root),)).fetchone()
        if row is None or row["indexed_at_ns"] is None:
            return None
        return ProjectIndex(row["root"], row["indexed_at_ns"], row["file_count"])

    def list_files(self, root: Path, *, limit: int = 100, offset: int = 0) -> list[FileEntry]:
        if limit < 1 or offset < 0:
            raise ValueError("limit must be positive and offset must be nonnegative")
        with self.database.connect() as connection:
            rows = connection.execute("""
                SELECT f.path, f.size_bytes, f.suffix, f.modified_time_ns
                FROM files f JOIN projects p ON p.id = f.project_id
                WHERE p.root = ? ORDER BY f.path LIMIT ? OFFSET ?
            """, (_root_key(root), limit, offset)).fetchall()
        return [FileEntry(row["path"], row["size_bytes"], row["suffix"], row["modified_time_ns"])
                for row in rows]
