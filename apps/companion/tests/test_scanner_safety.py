from pathlib import Path

import pytest

from myhelper_companion.repository.scanner import RepositoryScanner, ScanConfig


def paths(root: Path, config: ScanConfig | None = None) -> set[str]:
    return {entry.path for entry in RepositoryScanner(root, config).scan()}


def test_nested_ignore_rules_and_negation(tmp_path):
    (tmp_path / ".gitignore").write_text("*.log\n!keep.log\ncache/\n", encoding="utf-8")
    nested = tmp_path / "src"
    nested.mkdir()
    (nested / ".gitignore").write_text("!debug.log\nprivate.py\n", encoding="utf-8")
    cache = tmp_path / "cache"
    cache.mkdir()
    for file in (tmp_path / "drop.log", tmp_path / "keep.log", nested / "debug.log",
                 nested / "private.py", nested / "main.py", cache / "hidden.py"):
        file.write_text("content", encoding="utf-8")

    assert paths(tmp_path) == {".gitignore", "keep.log", "src/.gitignore",
                               "src/debug.log", "src/main.py"}


def test_sensitive_paths_require_explicit_opt_in(tmp_path):
    (tmp_path / ".env").write_text("secret", encoding="utf-8")
    (tmp_path / "PRIVATE.KEY").write_text("secret", encoding="utf-8")
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "config").write_text("secret", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("internal", encoding="utf-8")
    (tmp_path / "main.py").write_text("code", encoding="utf-8")

    config = ScanConfig(excluded_directories=frozenset(), allow_sensitive_files=True)
    assert paths(tmp_path) == {"main.py"}
    assert paths(tmp_path, config) == {".env", "PRIVATE.KEY", ".ssh/config", "main.py"}


def test_unreadable_ignore_rules_skip_subtree(tmp_path):
    (tmp_path / ".gitignore").write_bytes(b"\xff")
    (tmp_path / "main.py").write_text("code", encoding="utf-8")
    assert paths(tmp_path) == set()


def test_oversized_ignore_rules_skip_subtree(tmp_path):
    (tmp_path / ".gitignore").write_bytes(b"#" * 1_000_001)
    (tmp_path / "main.py").write_text("code", encoding="utf-8")
    assert paths(tmp_path) == set()


def test_git_worktree_marker_is_excluded(tmp_path):
    (tmp_path / ".git").write_text("gitdir: elsewhere", encoding="utf-8")
    (tmp_path / "main.py").write_text("code", encoding="utf-8")
    assert paths(tmp_path, ScanConfig(allow_sensitive_files=True)) == {"main.py"}


def test_symlinked_ignore_file_skips_subtree(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    rules = tmp_path / "rules"
    rules.write_text("*.py", encoding="utf-8")
    try:
        (project / ".gitignore").symlink_to(rules)
    except (OSError, NotImplementedError) as error:
        pytest.skip(f"Symlinks unavailable: {error}")
    (project / "main.py").write_text("code", encoding="utf-8")
    assert paths(project) == set()


def test_negative_size_limit_is_rejected():
    with pytest.raises(ValueError):
        ScanConfig(max_file_size_bytes=-1)
