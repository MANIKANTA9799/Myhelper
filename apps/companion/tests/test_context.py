import json

import pytest

from myhelper_companion.repository.context import RepositoryContextBuilder
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.repository.search import ProjectNotIndexedError
from myhelper_companion.storage.database import Database


@pytest.fixture
def context_project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    index = RepositoryIndexer(Database(tmp_path / "index.sqlite3"))
    return root, index, RepositoryContextBuilder(index)


def test_context_has_line_evidence_and_surrounding_code(context_project):
    root, index, builder = context_project
    (root / "app.py").write_text("one\ntwo\nTarget()\nfour\nfive\n", encoding="utf-8")
    index.refresh(root)
    bundle = builder.build(root, ["Target"], surrounding_lines=1)
    assert len(bundle.snippets) == 1
    snippet = bundle.snippets[0]
    assert (snippet.path, snippet.start_line, snippet.end_line) == ("app.py", 2, 4)
    assert snippet.text == "two\nTarget()\nfour"
    assert not snippet.stale
    assert json.loads(bundle.render())["sources"][0]["path"] == "app.py"


def test_overlapping_windows_do_not_duplicate_lines(context_project):
    root, index, builder = context_project
    (root / "app.py").write_text("a\nTarget\nTarget\nz\n", encoding="utf-8")
    index.refresh(root)
    bundle = builder.build(root, ["Target"], surrounding_lines=1)
    ranges = [(s.start_line, s.end_line) for s in bundle.snippets]
    assert ranges == [(1, 4)]


def test_budget_includes_json_escaping_and_metadata(context_project):
    root, index, builder = context_project
    (root / "app.py").write_text('before\nTarget("é")\nafter\n', encoding="utf-8")
    index.refresh(root)
    for budget in (14, 80, 150, 500):
        bundle = builder.build(root, ["Target"], budget_chars=budget)
        assert bundle.used_chars == len(bundle.render()) <= budget
        assert isinstance(json.loads(bundle.render())["sources"], list)
    assert builder.build(root, ["Target"], budget_chars=14).truncated


def test_ranks_files_and_limits_results(context_project):
    root, index, builder = context_project
    (root / "a.py").write_text("Alpha\n", encoding="utf-8")
    (root / "b.py").write_text("Alpha Beta\n", encoding="utf-8")
    index.refresh(root)
    bundle = builder.build(root, ["Alpha", "Beta"], max_files=1)
    assert [s.path for s in bundle.snippets] == ["b.py"]
    assert bundle.truncated


def test_current_content_and_privacy_rules(context_project):
    root, index, builder = context_project
    (root / "app.py").write_text("old", encoding="utf-8")
    (root / "private.py").write_text("Target", encoding="utf-8")
    index.refresh(root)
    (root / "app.py").write_text("Target changed", encoding="utf-8")
    (root / "new.py").write_text("Target", encoding="utf-8")
    (root / ".gitignore").write_text("private.py\n", encoding="utf-8")
    bundle = builder.build(root, ["Target"])
    assert [(s.path, s.stale) for s in bundle.snippets] == [("app.py", True)]


def test_filename_match_and_large_lines(context_project):
    root, index, builder = context_project
    (root / "Target.py").write_text("first\nsecond\n", encoding="utf-8")
    (root / "large.py").write_text("Target" + "x" * 5000, encoding="utf-8")
    index.refresh(root)
    bundle = builder.build(root, ["Target"], max_snippet_chars=100)
    assert [s.path for s in bundle.snippets] == ["Target.py"]
    assert bundle.truncated


def test_snippet_limit_preserves_separate_ranges(context_project):
    root, index, builder = context_project
    (root / "app.py").write_text("Target\na\nb\nTarget\nc\nTarget\n", encoding="utf-8")
    index.refresh(root)
    bundle = builder.build(root, ["Target"], surrounding_lines=0, max_snippets_per_file=2)
    assert [(s.start_line, s.end_line) for s in bundle.snippets] == [(1, 1), (4, 4)]
    assert bundle.truncated


def test_context_validation_and_unindexed_project(context_project):
    root, index, builder = context_project
    with pytest.raises(ProjectNotIndexedError):
        builder.build(root, ["Target"])
    for terms in ([], [""], ["a\nb"], "Target", ["x"] * 17):
        with pytest.raises(ValueError):
            builder.build(root, terms)
    with pytest.raises(ValueError):
        builder.build(root, ["Target"], budget_chars=1)
    with pytest.raises(ValueError):
        builder.build(root, ["Target"], surrounding_lines=-1)
