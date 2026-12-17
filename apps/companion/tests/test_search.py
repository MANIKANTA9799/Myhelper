import os

import pytest

from myhelper_companion.repository.content import read_project_text
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.repository.scanner import FileEntry, ScanConfig, ScanError
from myhelper_companion.repository.search import ProjectNotIndexedError, RepositorySearcher
from myhelper_companion.storage.database import Database


@pytest.fixture
def search_project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    index = RepositoryIndexer(Database(tmp_path / "index.sqlite3"))
    return root, index, RepositorySearcher(index)


def test_filename_content_and_literal_matching(search_project):
    root, index, search = search_project
    (root / "App.py").write_text("first\nUse a.b here\nA.B again\n", encoding="utf-8")
    index.refresh(root)

    names = search.search(root, "app", mode="filename")
    assert [(hit.path, hit.kind, hit.line_number) for hit in names.hits] == [
        ("App.py", "filename", None)
    ]
    content = search.search(root, "a.b", mode="content")
    assert [(hit.line_number, hit.excerpt) for hit in content.hits] == [
        (2, "Use a.b here"), (3, "A.B again")
    ]
    assert len(search.search(root, "a.b", mode="content", case_sensitive=True).hits) == 1
    assert not search.search(root, "a.b", mode="content").truncated


def test_reads_current_content_and_marks_stale_index(search_project):
    root, index, search = search_project
    file = root / "main.py"
    file.write_text("old", encoding="utf-8")
    index.refresh(root)
    file.write_text("new content", encoding="utf-8")
    (root / "new.py").write_text("new content", encoding="utf-8")

    result = search.search(root, "new", mode="content")
    assert [(hit.path, hit.stale) for hit in result.hits] == [("main.py", True)]
    index.refresh(root)
    assert len(search.search(root, "new", mode="content").hits) == 2


def test_current_ignore_and_sensitive_rules_apply_to_old_index(search_project):
    root, index, search = search_project
    (root / "private.py").write_text("needle", encoding="utf-8")
    (root / ".env").write_text("needle", encoding="utf-8")
    permissive = RepositoryIndexer(index.database, ScanConfig(allow_sensitive_files=True))
    permissive.refresh(root)
    (root / ".gitignore").write_text("private.py\n", encoding="utf-8")
    assert search.search(root, "needle", mode="content").hits == ()
    assert search.search(root, "private", mode="filename").hits == ()


def test_binary_oversized_and_invalid_utf8_are_skipped(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "binary").write_bytes(b"needle\x00")
    (root / "invalid").write_bytes(b"\xff")
    (root / "large").write_text("needle" * 10, encoding="utf-8")
    (root / "small").write_text("needle", encoding="utf-8")
    index = RepositoryIndexer(Database(tmp_path / "db.sqlite3"), ScanConfig(max_file_size_bytes=10))
    index.refresh(root)
    result = RepositorySearcher(index).search(root, "needle", mode="content")
    assert [hit.path for hit in result.hits] == ["small"]
    assert result.skipped_files == 3


def test_limits_and_excerpt(search_project):
    root, index, search = search_project
    (root / "a.py").write_text("x" * 100 + "needle" + "y" * 100 + "\nneedle", encoding="utf-8")
    index.refresh(root)
    result = search.search(root, "needle", mode="content", limit=1, excerpt_chars=20)
    assert result.truncated and len(result.hits) == 1
    assert len(result.hits[0].excerpt) <= 20
    assert "needle" in result.hits[0].excerpt
    assert not search.search(root, "needle", mode="content", limit=2).truncated


def test_unindexed_and_invalid_queries(search_project):
    root, _, search = search_project
    with pytest.raises(ProjectNotIndexedError):
        search.search(root, "word")
    for query in ("", "a\nb", "a" * 513):
        with pytest.raises(ValueError):
            search.search(root, query)
    with pytest.raises(ValueError):
        search.search(root, "word", limit=0)
    with pytest.raises(ValueError):
        search.search(root, "word", mode="regex")


def test_invalid_ignore_rules_fail_search_closed(search_project):
    root, index, search = search_project
    (root / "main.py").write_text("needle", encoding="utf-8")
    index.refresh(root)
    (root / ".gitignore").write_bytes(b"\xff")
    with pytest.raises(ScanError):
        search.search(root, "needle")


def test_reader_rejects_traversal_and_changed_metadata(search_project):
    root, _, _ = search_project
    file = root / "a.py"
    file.write_text("hello", encoding="utf-8")
    metadata = file.stat()
    entry = FileEntry("../outside", metadata.st_size, "", metadata.st_mtime_ns)
    assert read_project_text(root, entry, 100) is None
    entry = FileEntry("a.py", metadata.st_size + 1, ".py", metadata.st_mtime_ns)
    assert read_project_text(root, entry, 100) is None


def test_reader_rejects_symlink_to_external_file(search_project):
    root, _, _ = search_project
    external = root.parent / "outside"
    external.write_text("secret", encoding="utf-8")
    link = root / "link"
    try:
        link.symlink_to(external)
    except (OSError, NotImplementedError) as error:
        pytest.skip(f"Symlinks unavailable: {error}")
    metadata = external.stat()
    entry = FileEntry("link", metadata.st_size, "", metadata.st_mtime_ns)
    assert read_project_text(root, entry, 100) is None
