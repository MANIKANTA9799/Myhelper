import inspect
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from myhelper_companion.repository.scanner import (
    RepositoryScanner,
    ScanConfig,
)


def get_paths(scanner):
    return {entry.path for entry in scanner.scan()}


# 1. Nested directories

def test_nested_directories(tmp_path):
    (tmp_path / "src" / "utils").mkdir(parents=True)

    (tmp_path / "main.py").write_text("main")
    (tmp_path / "src" / "app.py").write_text("app")
    (tmp_path / "src" / "utils" / "helper.py").write_text("helper")

    scanner = RepositoryScanner(tmp_path)

    assert get_paths(scanner) == {
        "main.py",
        "src/app.py",
        "src/utils/helper.py",
    }


# 2. Default excluded directories

def test_excluded_directories(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "src").mkdir()

    (tmp_path / ".git" / "config").write_text("git")
    (tmp_path / "node_modules" / "package.js").write_text("package")
    (tmp_path / "src" / "main.py").write_text("main")

    scanner = RepositoryScanner(tmp_path)

    assert get_paths(scanner) == {"src/main.py"}


# 3. Custom exclusions

def test_custom_exclusions(tmp_path):
    (tmp_path / "generated").mkdir()
    (tmp_path / "src").mkdir()

    (tmp_path / "generated" / "output.py").write_text("generated")
    (tmp_path / "src" / "main.py").write_text("main")

    config = ScanConfig(
        excluded_directories=frozenset({"generated"})
    )

    scanner = RepositoryScanner(tmp_path, config)

    assert get_paths(scanner) == {"src/main.py"}


# 4. File metadata

def test_file_metadata(tmp_path):
    file = tmp_path / "example.py"
    file.write_text("hello world")

    expected_mtime = 1_700_000_000_000_000_000
    file_stat = file.stat()

    import os
    os.utime(file, ns=(expected_mtime, expected_mtime))

    scanner = RepositoryScanner(tmp_path)

    entries = list(scanner.scan())

    assert len(entries) == 1

    entry = entries[0]

    assert entry.path == "example.py"
    assert entry.size_bytes == 11
    assert entry.suffix == ".py"
    assert entry.modified_time_ns == file.stat().st_mtime_ns


# 5. Oversized files

def test_large_files_included_as_metadata(tmp_path):
    file = tmp_path / "large.txt"
    file.write_text("A" * 100)

    config = ScanConfig(max_file_size_bytes=10)

    scanner = RepositoryScanner(tmp_path, config)

    entries = list(scanner.scan())

    assert len(entries) == 1
    assert entries[0].path == "large.txt"
    assert entries[0].size_bytes == 100


# Helper for symlink tests

def create_symlink(target, link, is_directory=False):
    try:
        link.symlink_to(
            target,
            target_is_directory=is_directory
        )
    except (OSError, NotImplementedError) as error:
        pytest.skip(f"Symlinks unavailable: {error}")


# 6. External file symlinks

def test_external_symlink_skipped(tmp_path):
    project = tmp_path / "project"
    project.mkdir()

    external = tmp_path / "secret.txt"
    external.write_text("secret")

    create_symlink(external, project / "external.txt")

    (project / "main.py").write_text("main")

    scanner = RepositoryScanner(project)

    assert get_paths(scanner) == {"main.py"}


# 7. Internal file symlinks

def test_internal_symlink_skipped(tmp_path):
    original = tmp_path / "original.py"
    original.write_text("hello")

    create_symlink(original, tmp_path / "shortcut.py")

    scanner = RepositoryScanner(tmp_path)

    assert get_paths(scanner) == {"original.py"}


# 8. Directory symlinks

def test_directory_symlink_skipped(tmp_path):
    actual_dir = tmp_path / "actual"
    actual_dir.mkdir()
    (actual_dir / "main.py").write_text("main")

    create_symlink(
        actual_dir,
        tmp_path / "shortcut",
        is_directory=True
    )

    scanner = RepositoryScanner(tmp_path)

    assert get_paths(scanner) == {"actual/main.py"}


# 9. Broken symlinks

def test_broken_symlink_skipped(tmp_path):
    create_symlink(
        tmp_path / "missing.py",
        tmp_path / "broken.py"
    )

    (tmp_path / "main.py").write_text("main")

    scanner = RepositoryScanner(tmp_path)

    assert get_paths(scanner) == {"main.py"}


# 10. Symlink loops

def test_symlink_loop_skipped(tmp_path):
    create_symlink(
        "loop.py",
        tmp_path / "loop.py"
    )

    (tmp_path / "main.py").write_text("main")

    scanner = RepositoryScanner(tmp_path)

    assert get_paths(scanner) == {"main.py"}


# 11. Directory symlink loops

def test_directory_symlink_loop_skipped(tmp_path):
    nested = tmp_path / "nested"
    nested.mkdir()

    (nested / "main.py").write_text("main")

    create_symlink(
        nested,
        nested / "loop",
        is_directory=True
    )

    scanner = RepositoryScanner(tmp_path)

    assert get_paths(scanner) == {"nested/main.py"}


# 12. Generator and 100,000 entries

def test_generator_processes_100k_entries_lazily(
    tmp_path, monkeypatch
):
    from myhelper_companion.repository import scanner as scanner_module

    total_files = 100_000
    stat_calls = 0

    # Initialize before mocking Path methods
    scanner = RepositoryScanner(tmp_path)

    def fake_walk(root, **kwargs):
        files = [f"file_{i}.py" for i in range(total_files)]
        yield str(root), [], files

    # Keep your remaining mock functions here
    def fake_resolve(self, strict=False):
     return self


    def fake_is_symlink(self):
     return False


    def fake_stat(self):
     nonlocal stat_calls
     stat_calls += 1

     return SimpleNamespace(
            st_mode=stat.S_IFREG,
            st_size=100,
            st_mtime_ns=123456
        )
    monkeypatch.setattr(scanner_module.os, "walk", fake_walk)
    monkeypatch.setattr(Path, "resolve", fake_resolve)#type:ignore
    monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)#type:ignore
    monkeypatch.setattr(Path, "stat", fake_stat)#type:ignore

    entries = scanner.scan()

    assert inspect.isgenerator(entries)

    first = next(entries)

    assert first.path == "file_0.py"
    assert stat_calls == 1

    remaining = sum(1 for _ in entries)#type:ignore

    assert remaining == total_files - 1
    assert stat_calls == total_files