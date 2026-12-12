from pathlib import Path

import pytest

from myhelper_companion.repository.scanner import (
    FileEntry,
    RepositoryScanner,
    ScanConfig,
)


def test_rejects_missing_root(tmp_path):
    with pytest.raises((FileNotFoundError, NotADirectoryError, ValueError)):
        RepositoryScanner(tmp_path / "missing")


def test_rejects_file_as_root(tmp_path):
    file_path = tmp_path / "not-a-directory.txt"
    file_path.write_text("hello", encoding="utf-8")
    with pytest.raises((NotADirectoryError, ValueError)):
        RepositoryScanner(file_path)


def test_discovers_files_as_relative_posix_paths(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('hi')", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Demo", encoding="utf-8")

    entries = list(RepositoryScanner(tmp_path).scan())

    assert {entry.path for entry in entries} == {"src/main.py", "README.md"}
    assert all(isinstance(entry, FileEntry) for entry in entries)
    assert all(not Path(entry.path).is_absolute() for entry in entries)


def test_skips_default_excluded_directories(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("secret-ish", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("pass", encoding="utf-8")

    entries = list(RepositoryScanner(tmp_path).scan())

    assert [entry.path for entry in entries] == ["src/app.py"]


def test_custom_exclusions(tmp_path):
    (tmp_path / "generated").mkdir()
    (tmp_path / "generated" / "large.py").write_text("x", encoding="utf-8")
    (tmp_path / "app.py").write_text("x", encoding="utf-8")

    config = ScanConfig(excluded_directories=frozenset({"generated"}))
    entries = list(RepositoryScanner(tmp_path, config).scan())

    assert [entry.path for entry in entries] == ["app.py"]


def test_file_metadata(tmp_path):
    file_path = tmp_path / "sample.py"
    file_path.write_text("hello", encoding="utf-8")

    entry = next(RepositoryScanner(tmp_path).scan())

    assert entry.path == "sample.py"
    assert entry.size_bytes == 5
    assert entry.suffix == ".py"
    assert entry.modified_time_ns > 0
