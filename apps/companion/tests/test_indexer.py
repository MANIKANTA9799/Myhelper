import os
import sqlite3

import pytest

from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.repository.scanner import ScanError
from myhelper_companion.storage.database import Database


@pytest.fixture
def project_and_index(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    return root, RepositoryIndexer(Database(tmp_path / "data" / "index.sqlite3"))


def test_refresh_persists_changes_and_removes_missing_files(project_and_index):
    root, index = project_and_index
    (root / "a.py").write_text("a", encoding="utf-8")
    (root / "b.py").write_text("b", encoding="utf-8")
    first = index.refresh(root)
    assert (first.added, first.updated, first.unchanged, first.removed) == (2, 0, 0, 0)

    second = index.refresh(root)
    assert (second.added, second.updated, second.unchanged, second.removed) == (0, 0, 2, 0)

    (root / "a.py").write_text("longer", encoding="utf-8")
    (root / "b.py").unlink()
    (root / "c.py").write_text("c", encoding="utf-8")
    third = index.refresh(root)
    assert (third.added, third.updated, third.unchanged, third.removed) == (1, 1, 0, 1)

    reopened = RepositoryIndexer(Database(index.database.path))
    project = reopened.get_project(root)
    assert project is not None and project.file_count == 2
    assert project.indexed_at_ns == third.indexed_at_ns
    assert [entry.path for entry in reopened.list_files(root)] == ["a.py", "c.py"]
    assert [entry.path for entry in reopened.list_files(root, limit=1, offset=1)] == ["c.py"]


def test_modification_time_detects_same_size_change(project_and_index):
    root, index = project_and_index
    file = root / "a.py"
    file.write_text("aaa", encoding="utf-8")
    original = file.stat().st_mtime_ns
    index.refresh(root)
    file.write_text("bbb", encoding="utf-8")
    os.utime(file, ns=(original, original + 5_000_000_000))
    result = index.refresh(root)
    assert result.updated == 1


def test_failed_scan_preserves_previous_snapshot(project_and_index):
    root, index = project_and_index
    (root / "a.py").write_text("a", encoding="utf-8")
    first = index.refresh(root)
    (root / "a.py").unlink()
    (root / ".gitignore").write_bytes(b"\xff")

    with pytest.raises(ScanError):
        index.refresh(root)
    assert [entry.path for entry in index.list_files(root)] == ["a.py"]
    project = index.get_project(root)
    assert project is not None and project.indexed_at_ns == first.indexed_at_ns


def test_failed_first_scan_does_not_register_project(project_and_index):
    root, index = project_and_index
    (root / ".gitignore").write_bytes(b"\xff")
    with pytest.raises(ScanError):
        index.refresh(root)
    assert index.get_project(root) is None


def test_database_inside_project_is_not_indexed(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "main.py").write_text("code", encoding="utf-8")
    index = RepositoryIndexer(Database(root / "index.sqlite3"))
    index.refresh(root)
    index.refresh(root)
    assert [entry.path for entry in index.list_files(root)] == ["main.py"]


def test_projects_are_isolated(project_and_index):
    root, index = project_and_index
    other = root.parent / "other"
    other.mkdir()
    (root / "a.py").write_text("a", encoding="utf-8")
    (other / "b.py").write_text("b", encoding="utf-8")
    index.refresh(root)
    index.refresh(other)
    (root / "a.py").unlink()
    assert index.refresh(root).removed == 1
    assert [entry.path for entry in index.list_files(other)] == ["b.py"]


def test_unknown_project_and_invalid_pagination(project_and_index):
    root, index = project_and_index
    assert index.get_project(root) is None
    assert index.list_files(root) == []
    with pytest.raises(ValueError):
        index.list_files(root, limit=0)
    with pytest.raises(ValueError):
        index.list_files(root, offset=-1)


def test_unrelated_database_is_not_modified(tmp_path):
    path = tmp_path / "existing.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE unrelated (value TEXT)")
    with pytest.raises(RuntimeError, match="unversioned"):
        with Database(path).connect():
            pass
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
        assert connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [
            ("unrelated",)
        ]


def test_versioned_database_from_another_app_is_rejected(tmp_path):
    path = tmp_path / "other.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version = 1")
    with pytest.raises(RuntimeError, match="does not belong"):
        with Database(path).connect():
            pass
