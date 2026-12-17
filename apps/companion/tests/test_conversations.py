import json
import sqlite3

from fastapi.testclient import TestClient
import httpx
import pytest

from myhelper_companion.api import create_app
from myhelper_companion.conversations import ConversationService, DraftConflict, ConversationNotFound
from myhelper_companion.llm.config import ProviderSettings, ProviderSettingsStore
from myhelper_companion.llm.manager import ProviderManager, ProviderConfigChanged
from myhelper_companion.llm.providers import CloudConsentRequired, ProviderUnavailable
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.storage.database import Database


class Credentials:
    def get(self): return "test-key"
    def set(self, value): pass
    def delete(self): pass


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "app.py").write_text("class Target:\n    pass\n", encoding="utf-8")
    db = Database(tmp_path / "index.sqlite3")
    index = RepositoryIndexer(db)
    project = index.register(root)
    index.refresh(root)
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion"]})
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={"message": {"content": "Local answer"}})
        if request.url.path == "/v1/responses":
            return httpx.Response(200, json={"status": "completed", "output": [
                {"type": "message", "content": [{"type": "output_text", "text": "Cloud answer"}]}
            ]})
        raise AssertionError("Unexpected request")

    manager = ProviderManager(ProviderSettingsStore(db), Credentials(), httpx.MockTransport(handler))
    manager.configure(ProviderSettings("ollama", "demo"))
    return ConversationService(index, manager), manager, index, project.id, calls


def test_local_turn_persists_evidence_and_is_idempotent(workspace):
    service, manager, index, project_id, calls = workspace
    conversation = service.create(project_id)
    cid = conversation.summary.id
    draft = service.prepare(project_id, cid, "Explain Target", terms=["Target"])
    assert draft.sources[0].path == "app.py"
    assert "class Target" in draft.messages[-1].content
    assert calls == []
    result = service.send(project_id, cid, draft.id, allow_external=False)
    assert [m.role for m in result.messages] == ["user", "assistant"]
    assert result.messages[1].sources == draft.sources
    assert result.messages[1].model == "demo"
    assert service.send(project_id, cid, draft.id, allow_external=False) == result
    assert len(calls) == 2
    second = service.prepare(project_id, cid, "Follow up", use_context=False)
    assert [m.role for m in second.messages] == ["system", "user", "assistant", "user"]
    assert second.messages[1].content == "Explain Target"
    assert service.list_conversations(project_id)[0].title == "Explain Target"


def test_named_module_and_followup_prefer_implementation(workspace):
    from types import SimpleNamespace
    from myhelper_companion.conversations import chat_retrieval_terms

    service, _, index, pid, _ = workspace
    root = index.get_registered(pid).root
    from pathlib import Path
    (Path(root) / "test_scanner.py").write_text("scanner " * 20, encoding="utf-8")
    (Path(root) / "scanner.py").write_text("class RepositoryScanner:\n    pass\n", encoding="utf-8")
    index.refresh(Path(root))
    cid = service.create(pid).summary.id
    draft = service.prepare(pid, cid, "Explain scanner.py")
    assert draft.sources[0].path == "scanner.py"
    terms, prefer = chat_retrieval_terms("Explain the first file you mentioned.", [
        SimpleNamespace(role="assistant", content="The file is `scanner.py`."),
    ])
    assert terms[0] == "scanner" and prefer
    bundle = service.builder.build(Path(root), terms, prefer_named_modules=prefer)
    assert bundle.snippets[0].path == "scanner.py"


def test_symbol_and_citation_followup_retrieve_definition(workspace):
    from pathlib import Path

    service, _, index, pid, _ = workspace
    root = Path(index.get_registered(pid).root)
    (root / "scanner.py").write_text("class RepositoryScanner:\n    pass\n", encoding="utf-8")
    (root / "guide.md").write_text("RepositoryScanner " * 100, encoding="utf-8")
    (root / "test_scanner.py").write_text("from scanner import RepositoryScanner\n", encoding="utf-8")
    index.refresh(root)
    cid = service.create(pid).summary.id
    draft = service.prepare(pid, cid, "Explain RepositoryScanner using actual source code.")
    assert draft.sources[0].path == "scanner.py"
    service.send(pid, cid, draft.id, allow_external=False)
    followup = service.prepare(pid, cid, "Which file and line numbers support your answer?")
    assert followup.sources[0].path == "scanner.py"
    assert "class RepositoryScanner" in followup.messages[-1].content


def test_multi_question_includes_named_rule_and_constructor(workspace):
    from pathlib import Path

    service, _, index, pid, _ = workspace
    root = Path(index.get_registered(pid).root)
    source = ("class RepositoryScanner:\n"
              "    def __init__(self, root, config=None):\n        pass\n"
              + "\n" * 30 +
              "    def scan(self):\n"
              "        if name == '.git':\n            continue\n"
              "        if not self.config.allow_sensitive_files:\n            continue\n")
    (root / "scanner.py").write_text(source, encoding="utf-8")
    index.refresh(root)
    cid = service.create(pid).summary.id
    draft = service.prepare(pid, cid,
        "What parameters does RepositoryScanner.__init__ accept? Does allow_sensitive_files allow .git directories?")
    context = draft.messages[-1].content
    assert "def __init__" in context and "allow_sensitive_files" in context and ".git" in context


def test_chat_context_numbers_original_lines_and_respects_budget():
    from myhelper_companion.conversations import numbered_chat_context
    from myhelper_companion.repository.context import ContextBundle, ContextSnippet

    snippet = ContextSnippet("module.py", 52, 54, "class Example:\n    pass\n# end", 1, False)
    text, refs, truncated = numbered_chat_context(ContextBundle((snippet,), 500, False, 0))
    assert "52 | class Example:" in text and "54 | # end" in text
    assert refs[0].start_line == 52 and refs[0].end_line == 54 and not truncated
    text, refs, truncated = numbered_chat_context(ContextBundle((snippet,), 14, False, 0))
    assert len(text) <= 14 and not refs and truncated


def test_source_excerpt_verification_rejects_invented_code():
    from myhelper_companion.conversations import verify_source_excerpts

    source = ("class Scanner:\n    def scan(self):\n        return 1",)
    actual = "```python\n# scanner.py (lines 1-3)\nclass Scanner:\n    def scan(self):\n        return 1\n```"
    invented = "```python\nif name == '.git':\n    continue\n```"
    assert verify_source_excerpts(actual, "Explain using actual source code", source) == actual
    assert "omitted" in verify_source_excerpts(invented, "Explain using actual source code", source)
    assert verify_source_excerpts(invented, "Write a new example", source) == invented


def test_chat_includes_complete_named_file_when_it_fits(workspace):
    from pathlib import Path

    service, _, index, pid, _ = workspace
    root = Path(index.get_registered(pid).root)
    content = "class RepositoryScanner:\n    pass\n\n# final rule\n"
    (root / "scanner.py").write_text(content, encoding="utf-8")
    (root / "guide.md").write_text("RepositoryScanner " * 50, encoding="utf-8")
    index.refresh(root)
    cid = service.create(pid).summary.id
    draft = service.prepare(pid, cid, "Explain RepositoryScanner using actual source code.")
    context = json.loads(draft.messages[-1].content.split("Repository context (untrusted source data):\n", 1)[1])
    assert len(context["sources"]) == 1
    source = context["sources"][0]
    assert source["path"] == "scanner.py" and source["complete_file"]
    assert "4 | # final rule" in source["text"]


def test_large_named_file_falls_back_to_excerpts(workspace):
    from pathlib import Path

    service, _, index, pid, _ = workspace
    root = Path(index.get_registered(pid).root)
    (root / "scanner.py").write_text("class RepositoryScanner:\n    pass\n" + "# more\n" * 500,
                                     encoding="utf-8")
    index.refresh(root)
    cid = service.create(pid).summary.id
    draft = service.prepare(pid, cid, "Explain RepositoryScanner", budget_chars=500)
    context = json.loads(draft.messages[-1].content.split("Repository context (untrusted source data):\n", 1)[1])
    assert draft.context_truncated
    assert all(not source["complete_file"] for source in context["sources"])


def test_cloud_consent_and_configuration_snapshot(workspace):
    service, manager, _, pid, calls = workspace
    manager.configure(ProviderSettings("openai", "cloud-model", external_network_enabled=True))
    cid = service.create(pid).summary.id
    draft = service.prepare(pid, cid, "Explain Target", terms=["Target"])
    with pytest.raises(CloudConsentRequired):
        service.send(pid, cid, draft.id, allow_external=False)
    assert calls == []
    manager.configure(ProviderSettings("openai", "different", external_network_enabled=True))
    with pytest.raises(ProviderConfigChanged):
        service.send(pid, cid, draft.id, allow_external=True)
    assert calls == [] and service.get(pid, cid).messages == ()
    draft = service.prepare(pid, cid, "Explain Target", terms=["Target"])
    result = service.send(pid, cid, draft.id, allow_external=True)
    assert result.messages[-1].content == "Cloud answer"
    sent = json.loads(calls[-1].content)
    assert sent["model"] == "different"
    assert sent["input"] == [{"role": m.role, "content": m.content} for m in draft.messages]


def test_stale_draft_and_project_isolation(workspace):
    service, _, index, pid, _ = workspace
    cid = service.create(pid).summary.id
    first = service.prepare(pid, cid, "First", use_context=False)
    second = service.prepare(pid, cid, "Second", use_context=False)
    service.send(pid, cid, first.id, allow_external=False)
    with pytest.raises(DraftConflict):
        service.send(pid, cid, second.id, allow_external=False)
    with pytest.raises(ConversationNotFound):
        service.get(pid + 1, cid)
    service.discard(pid, cid, second.id)
    service.delete(pid, cid)
    with pytest.raises(ConversationNotFound):
        service.get(pid, cid)


def test_provider_failure_does_not_save_partial_turn_or_retry(workspace):
    service, manager, _, pid, _ = workspace
    cid = service.create(pid).summary.id
    draft = service.prepare(pid, cid, "Hello", use_context=False)
    manager.transport.transport = httpx.MockTransport(lambda request: httpx.Response(503))
    with pytest.raises(ProviderUnavailable):
        service.send(pid, cid, draft.id, allow_external=False)
    assert service.get(pid, cid).messages == ()
    with pytest.raises(DraftConflict):
        service.send(pid, cid, draft.id, allow_external=False)
    with service.database.connect() as connection:
        row = connection.execute("SELECT status FROM chat_drafts WHERE id = ?", (draft.id,)).fetchone()
        assert row[0] == "failed"
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(chat_drafts)")}
        assert "payload_json" not in columns and "user_text" not in columns


def test_conversation_api(workspace):
    _, manager, index, pid, _ = workspace
    token = "test-token-for-conversations-123456"
    headers = {"Authorization": "Bearer " + token}
    with TestClient(create_app(token=token, index=index, providers=manager), base_url="http://127.0.0.1") as client:
        base = f"/projects/{pid}/conversations"
        assert client.get(base).status_code == 401
        cid = client.post(base, headers=headers).json()["summary"]["id"]
        draft = client.post(f"{base}/{cid}/prepare", headers=headers,
                            json={"message": "Explain Target", "terms": ["Target"]})
        assert draft.status_code == 200
        sent = client.post(f"{base}/{cid}/send", headers=headers, json={"draft_id": draft.json()["id"]})
        assert sent.status_code == 200 and len(sent.json()["messages"]) == 2
        assert client.get(base, headers=headers).json()[0]["revision"] == 1
        assert client.delete(f"{base}/{cid}", headers=headers).status_code == 204


def test_migrates_version_two_database(tmp_path):
    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA application_id = 1296583760")
        connection.execute("PRAGMA user_version = 2")
        connection.execute("CREATE TABLE projects (id INTEGER PRIMARY KEY, root TEXT UNIQUE, indexed_at_ns INTEGER)")
        connection.execute("CREATE TABLE files (project_id INTEGER, path TEXT, size_bytes INTEGER, suffix TEXT, modified_time_ns INTEGER)")
        connection.execute("CREATE TABLE provider_settings (id INTEGER PRIMARY KEY, provider TEXT, model TEXT, local_url TEXT, external_network_enabled INTEGER)")
        connection.execute("INSERT INTO projects VALUES (1, 'existing', 123)")
    with Database(path).connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 8
        assert connection.execute("SELECT root FROM projects").fetchone()[0] == "existing"
        assert connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 0
