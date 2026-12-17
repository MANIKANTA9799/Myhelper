import json
import sqlite3

from fastapi.testclient import TestClient
import pytest

from myhelper_companion.api import create_app
from myhelper_companion.llm.config import ProviderSettings, ProviderSettingsStore
from myhelper_companion.llm.manager import ProviderConfigChanged
from myhelper_companion.llm.providers import ChatResponse, CloudConsentRequired, ModelCapabilities
from myhelper_companion.orchestration import Orchestrator
from myhelper_companion.orchestration.service import RunConflict
from myhelper_companion.orchestration.specialist_outputs import _validate_patch, validate_output, SpecialistOutputError
from myhelper_companion.orchestration.specialists import SpecialistAgent, requests_read_only_review, specialist_search_terms
from myhelper_companion.repository.context import ContextSnippet
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.repository.scanner import RepositoryScanner
from myhelper_companion.storage.database import Database


PATCH = "--- a/module.py\n+++ b/module.py\n@@ -1,2 +1,2 @@\n class Widget:\n-    pass\n+    value = 1\n"


def test_rejects_python_patch_with_lost_indentation():
    source = "def average(numbers):\n    if not numbers:\n        return 0\n    return sum(numbers) // len(numbers)"
    snippets = (ContextSnippet("calculator.py", 1, 4, source, 1, False),)
    patch = ("--- a/calculator.py\n+++ b/calculator.py\n@@ -4,1 +4,1 @@\n"
             "-    return sum(numbers) // len(numbers)\n+return sum(numbers) / len(numbers)\n")
    with pytest.raises(ValueError, match="invalid syntax"):
        _validate_patch(patch, snippets)
    _validate_patch(patch.replace("+return", "+    return"), snippets)


def test_numeric_call_examples_are_concrete_test_cases():
    from myhelper_companion.orchestration.quality import quality_warnings

    artifact = {"test_cases": ["Scenario: average([1, 2]). Expected: 1.5",
                               "Scenario: average([]). Expected: 0"],
                "sources": [{"path": "calculator.py"}]}
    assert not quality_warnings("testing", artifact, ["calculator"], [])


def test_specialist_search_ignores_generic_instructions():
    terms = specialist_search_terms("Investigate repository indexing and suggest improvements. "
                                    "Include relevant files and tests. Do not modify any files.")
    assert "indexing" in terms and "indexer" in terms and "test_indexer" in terms
    assert "modify" not in terms and "tests" not in terms and "suggest" not in terms


def test_source_ids_and_read_only_review_are_enforced(tmp_path):
    snippets = (ContextSnippet("module.py", 4, 5, "class Widget:\n    pass", 1, False),)
    agent = SpecialistAgent("coding")
    request = "Review Widget. Do not modify any files."
    assert requests_read_only_review(request)
    schema = agent.request(request, snippets, []).response_schema
    assert schema["properties"]["edits"]["maxItems"] == 0
    assert schema["properties"]["new_files"]["maxItems"] == 0
    data = {"summary": "No changes needed", "confidence": "certain", "source_ids": [1],
            "edits": [], "new_files": [], "no_changes_reason": "Review only"}
    artifact, _ = agent.validate(json.dumps(data), snippets, tmp_path, None, read_only=True)
    assert artifact["sources"] == [{"path": "module.py", "start_line": 4, "end_line": 5}]
    for ids in ([2], [True], [1, 1]):
        with pytest.raises(SpecialistOutputError):
            agent.validate(json.dumps({**data, "source_ids": ids}), snippets, tmp_path, None, read_only=True)
    with pytest.raises(SpecialistOutputError, match="read-only"):
        agent.validate(json.dumps({**data, "new_files": [{"path": "test.py", "lines": ["pass"]}]}),
                       snippets, tmp_path, None, read_only=True)


def test_structured_test_cases_are_readable_and_checked(tmp_path):
    from myhelper_companion.orchestration.quality import quality_warnings
    agent = SpecialistAgent("testing")
    snippets = (ContextSnippet("module.py", 1, 2, "class Widget:\n    pass", 1, False),)
    data = {"summary": "Widget tests", "confidence": "certain", "source_ids": [1], "patch": None,
            "test_cases": [{"scenario": "Set Widget.value to 1", "expected": "The value equals 1"}]}
    artifact, _ = agent.validate(json.dumps(data), snippets, tmp_path, None)
    assert artifact["test_cases"] == ["Scenario: Set Widget.value to 1. Expected: The value equals 1"]
    assert not quality_warnings("testing", artifact, ["Widget"], [{"sources": artifact["sources"]}])
    data["test_cases"] = [{"scenario": "Check value", "expected": "OK"}]
    artifact, _ = agent.validate(json.dumps(data), snippets, tmp_path, None)
    assert quality_warnings("testing", artifact, ["Widget"], [{"sources": artifact["sources"]}])
    data["test_cases"] = [{"scenario": "The widget stores a value", "expected": "The widget stores a value"}]
    artifact, _ = agent.validate(json.dumps(data), snippets, tmp_path, None)
    assert quality_warnings("testing", artifact, ["Widget"], [{"sources": artifact["sources"]}])


class FakeProvider:
    def __init__(self, database):
        self.settings = ProviderSettingsStore(database)
        self.settings.save(ProviderSettings("ollama", "test"))
        self.output = None
        self.calls = []
        self.context_length = 8192

    def capabilities(self, *, allow_external, expected):
        return ModelCapabilities(expected.provider, expected.model, self.context_length, False, "test")

    def chat(self, request, *, allow_external, expected):
        self.calls.append(request)
        return ChatResponse(expected.provider, expected.model, json.dumps(self.output), "complete", None, None)


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "module.py").write_text("class Widget:\n    pass\n", encoding="utf-8")
    database = Database(tmp_path / "data.sqlite3")
    index = RepositoryIndexer(database)
    pid = index.register(root).id
    index.refresh(root)
    provider = FakeProvider(database)
    return Orchestrator(index, providers=provider), provider, index, pid, root


def output(role, confidence="certain"):
    data = {"summary": "Widget change", "confidence": confidence,
            "sources": [{"path": "module.py", "start_line": 1, "end_line": 2}]}
    data.update({"research": {"findings": ["Widget exists"]}, "planning": {"steps": ["Update Widget"]},
                 "coding": {"patch": PATCH, "edits": []},
                 "testing": {"test_cases": ["Set Widget.value to 1 and assert it equals 1"]},
                 "review": {"findings": [{"severity": "info", "description":
                     "The proposed Widget value remains confined to module.py."}]}}[role])
    return data


def send_next(service, provider, pid, rid, role):
    draft = service.specialists.prepare(pid, rid, ["Widget"])
    assert draft["role"] == role
    provider.output = output(role)
    return service.specialists.send(pid, rid, draft["id"], allow_external=False)


def test_full_workflow_requires_patch_review(workspace):
    service, provider, _, pid, root = workspace
    rid = service.create(pid, "Update Widget", workflow="engineering")["id"]
    with pytest.raises(RunConflict):
        service.step(pid, rid)
    send_next(service, provider, pid, rid, "research")
    send_next(service, provider, pid, rid, "planning")
    run = send_next(service, provider, pid, rid, "coding")
    assert run["reviews"][0]["status"] == "pending"
    with pytest.raises(RunConflict):
        service.specialists.prepare(pid, rid)
    service.review(pid, rid, run["reviews"][0]["id"], approve=True)
    send_next(service, provider, pid, rid, "testing")
    run = send_next(service, provider, pid, rid, "review")
    assert run["status"] == "succeeded"
    assert len(provider.calls) == 5
    assert (root / "module.py").read_text(encoding="utf-8") == "class Widget:\n    pass\n"
    assert "prior_artifacts" in provider.calls[-1].messages[1].content


def test_vague_testing_and_review_require_review_and_retry_feedback(workspace):
    service, provider, _, pid, _ = workspace
    rid = service.create(pid, "Update Widget", workflow="engineering")["id"]
    send_next(service, provider, pid, rid, "research")
    send_next(service, provider, pid, rid, "planning")
    run = send_next(service, provider, pid, rid, "coding")
    service.review(pid, rid, run["reviews"][-1]["id"], approve=True)
    draft = service.specialists.prepare(pid, rid, ["Widget"])
    provider.output = {**output("testing"), "test_cases": ["Check value"]}
    run = service.specialists.send(pid, rid, draft["id"], allow_external=False)
    review = run["reviews"][-1]
    assert review["reason"] == "Output quality requires review"
    assert run["tasks"][3]["result"]["quality_warnings"]
    service.review(pid, rid, review["id"], approve=False)
    service.retry(pid, rid)
    draft = service.specialists.prepare(pid, rid, ["Widget"])
    assert "observable expected result" in draft["messages"][1]["content"]
    provider.output = output("testing")
    run = service.specialists.send(pid, rid, draft["id"], allow_external=False)
    assert not run["tasks"][3]["result"].get("quality_warnings")
    draft = service.specialists.prepare(pid, rid, ["Widget"])
    provider.output = {**output("review"), "findings": [{"severity": "info", "description": "Reviewed"}]}
    run = service.specialists.send(pid, rid, draft["id"], allow_external=False)
    assert run["reviews"][-1]["reason"] == "Output quality requires review"


def test_uncertainty_and_rejection_allow_explicit_retry(workspace):
    service, provider, _, pid, _ = workspace
    rid = service.create(pid, "Widget", workflow="engineering")["id"]
    draft = service.specialists.prepare(pid, rid)
    provider.output = output("research", "uncertain")
    run = service.specialists.send(pid, rid, draft["id"], allow_external=False)
    review_id = run["reviews"][0]["id"]
    rejected = service.review(pid, rid, review_id, approve=False)
    assert rejected["status"] == "failed"
    service.retry(pid, rid)
    run = send_next(service, provider, pid, rid, "research")
    assert run["tasks"][0]["attempt"] == 2
    with pytest.raises(RunConflict):
        service.review(pid, rid, review_id, approve=True)


def test_cloud_preview_consent_config_and_capability(workspace):
    service, provider, _, pid, _ = workspace
    provider.settings.save(ProviderSettings("openai", "cloud", external_network_enabled=True))
    rid = service.create(pid, "Widget", workflow="engineering", min_context_length=4096)["id"]
    draft = service.specialists.prepare(pid, rid)
    assert "class Widget:" in draft["messages"][1]["content"]
    with pytest.raises(CloudConsentRequired):
        service.specialists.send(pid, rid, draft["id"], allow_external=False)
    assert provider.calls == []
    provider.output = output("research")
    run = service.specialists.send(pid, rid, draft["id"], allow_external=True)
    assert run["tasks"][0]["status"] == "succeeded"
    with pytest.raises(RunConflict):
        service.specialists.send(pid, rid, draft["id"], allow_external=True)
    draft = service.specialists.prepare(pid, rid)
    provider.settings.save(ProviderSettings("ollama", "other"))
    with pytest.raises(ProviderConfigChanged):
        service.specialists.send(pid, rid, draft["id"], allow_external=True)
    assert len(provider.calls) == 1
    provider.settings.save(ProviderSettings("openai", "cloud", external_network_enabled=True))
    provider.context_length = None
    run = service.specialists.send(pid, rid, draft["id"], allow_external=True)
    assert run["status"] == "failed"
    assert "CapabilityUnavailable" in run["tasks"][1]["error"]
    assert len(provider.calls) == 1


def test_invalid_artifacts_fail_without_applying(workspace):
    service, provider, _, pid, _ = workspace
    rid = service.create(pid, "Widget", workflow="engineering")["id"]
    draft = service.specialists.prepare(pid, rid)
    provider.output = output("research")
    provider.output["sources"][0]["path"] = "../secret"
    run = service.specialists.send(pid, rid, draft["id"], allow_external=False)
    assert run["status"] == "failed"
    assert run["tasks"][0]["result"] is None


def test_failed_planning_can_retry_with_safe_diagnostics(workspace):
    service, provider, _, pid, _ = workspace
    rid = service.create(pid, "Widget", workflow="engineering")["id"]
    send_next(service, provider, pid, rid, "research")
    draft = service.specialists.prepare(pid, rid, ["Widget"])
    provider.output = {**output("planning"), "steps": "private model text"}
    failed = service.specialists.send(pid, rid, draft["id"], allow_external=False)
    error = failed["tasks"][1]["error"]
    assert failed["status"] == "failed" and "steps must be a list" in error
    assert "private model text" not in error
    assert failed["tasks"][1]["failures"][0]["message"] == error
    queued = service.retry(pid, rid)
    assert queued["status"] == "queued" and queued["tasks"][1]["error"] is None
    assert queued["tasks"][1]["failures"][0]["message"] == error
    draft = service.specialists.prepare(pid, rid, ["Widget"])
    assert "steps must be a list" in draft["messages"][1]["content"]
    provider.output = output("planning")
    done = service.specialists.send(pid, rid, draft["id"], allow_external=False)
    assert done["tasks"][1]["status"] == "succeeded"
    assert done["tasks"][1]["attempt"] == 2
    assert done["tasks"][1]["failures"][0]["message"] == error
    assert provider.calls[-1].response_schema["required"]


def test_patch_validation_rejects_wrong_source_and_traversal():
    snippets = (ContextSnippet("module.py", 1, 2, "class Widget:\n    pass", 1, False),)
    _validate_patch(PATCH, snippets)
    for patch in (PATCH.replace("    pass", "    wrong"), PATCH.replace("module.py", "../secret"),
                  PATCH.replace("-1,2", "-1,3"), PATCH.replace("+1,2", "+9,2"), "not a diff"):
        with pytest.raises(ValueError):
            _validate_patch(patch, snippets)


def test_coding_patch_presentation_is_normalized_before_review():
    snippets = (ContextSnippet("module.py", 1, 2, "class Widget:\n    pass", 1, False),)
    git_patch = "diff --git a/module.py b/module.py\nindex abc123..def456 100644\n" + PATCH
    for patch in (PATCH, "\n```diff\n" + PATCH + "```\n", "```patch\n" + git_patch + "```"):
        data = {**output("coding"), "patch": patch}
        artifact, reason = validate_output("coding", json.dumps(data), snippets)
        assert artifact["patch"] == PATCH and reason == "Patch proposal requires review"

    for patch in (git_patch.replace("b/module.py\n", "b/other.py\n", 1),
                  "Here is the patch:\n" + PATCH, "```diff\n" + PATCH,
                  git_patch.replace("    pass", "    wrong")):
        with pytest.raises(SpecialistOutputError):
            validate_output("coding", json.dumps({**output("coding"), "patch": patch}), snippets)


def test_new_file_git_header_is_normalized_with_policy():
    patch = ("diff --git a/test_widget.py b/test_widget.py\nnew file mode 100644\n"
             "index 0000000..abc1234\n--- /dev/null\n+++ b/test_widget.py\n"
             "@@ -0,0 +1,1 @@\n+def test_widget(): pass\n")
    artifact, _ = validate_output("coding", json.dumps({**output("coding"), "sources": [], "patch": patch}),
                                  (), lambda path: path == "test_widget.py")
    assert artifact["patch"].startswith("--- /dev/null\n+++ b/test_widget.py\n")
    with pytest.raises(SpecialistOutputError):
        validate_output("coding", json.dumps({**output("coding"), "sources": [], "patch": patch}), (), lambda _: False)


def test_investigation_can_finish_without_a_patch(workspace):
    service, provider, _, pid, _ = workspace
    rid = service.create(pid, "Investigate Widget without changes", workflow="engineering")["id"]
    send_next(service, provider, pid, rid, "research")
    send_next(service, provider, pid, rid, "planning")
    draft = service.specialists.prepare(pid, rid, ["Widget"])
    provider.output = {**output("coding"), "patch": None, "no_changes_reason": "Investigation only"}
    run = service.specialists.send(pid, rid, draft["id"], allow_external=False)
    assert run["tasks"][2]["status"] == "succeeded" and not run["reviews"]
    with pytest.raises(SpecialistOutputError, match="no_changes_reason"):
        validate_output("coding", json.dumps({**output("coding"), "patch": None}), ())


def test_line_edits_compile_to_reviewable_patch_and_reject_invalid_edits(workspace):
    service, provider, _, pid, _ = workspace
    rid = service.create(pid, "Update Widget", workflow="engineering")["id"]
    send_next(service, provider, pid, rid, "research")
    send_next(service, provider, pid, rid, "planning")
    draft = service.specialists.prepare(pid, rid, ["Widget"])
    provider.output = {**output("coding"), "patch": None, "edits": [{
        "path": "module.py", "start_line": 2, "end_line": 2, "old_lines": ["    pass"], "new_lines": ["    value = 1"],
    }]}
    run = service.specialists.send(pid, rid, draft["id"], allow_external=False)
    assert run["tasks"][2]["status"] == "succeeded"
    assert "-    pass\n+    value = 1" in run["reviews"][0]["artifact"]["patch"]

    snippets = (ContextSnippet("module.py", 1, 2, "class Widget:\n    pass", 1, False),)
    edit = provider.output["edits"][0]
    for bad in ({**edit, "path": "../secret"}, {**edit, "old_lines": ["wrong"]},
                {**edit, "new_lines": ["bad\nline"]}):
        with pytest.raises(SpecialistOutputError):
            validate_output("coding", json.dumps({**provider.output, "edits": [bad]}), snippets)
    with pytest.raises(SpecialistOutputError, match="overlap"):
        validate_output("coding", json.dumps({**provider.output, "edits": [edit, edit]}), snippets)


def test_numbered_range_edits_read_original_lines_from_context(workspace):
    service, provider, _, pid, _ = workspace
    rid = service.create(pid, "Update Widget", workflow="engineering")["id"]
    send_next(service, provider, pid, rid, "research")
    send_next(service, provider, pid, rid, "planning")
    draft = service.specialists.prepare(pid, rid, ["Widget"])
    data = json.loads(draft["messages"][1]["content"])
    assert data["sources"][0]["numbered_lines"][1] == {"line": 2, "text": "    pass"}
    provider.output = {**output("coding"), "patch": None, "edits": [{
        "path": "module.py", "start_line": 2, "end_line": 2, "new_lines": ["    value = 1"],
    }]}
    run = service.specialists.send(pid, rid, draft["id"], allow_external=False)
    assert "-    pass\n+    value = 1" in run["reviews"][0]["artifact"]["patch"]
    snippets = (ContextSnippet("module.py", 1, 2, "class Widget:\n    pass", 1, False),)
    edit = provider.output["edits"][0]
    for bad in ({**edit, "end_line": 3}, {**edit, "end_line": 1}, {**edit, "old_lines": ["wrong"]}):
        with pytest.raises(SpecialistOutputError):
            validate_output("coding", json.dumps({**provider.output, "edits": [bad]}), snippets)


def test_coding_schema_uses_structured_changes_and_checks_new_files():
    from myhelper_companion.orchestration.specialists import SpecialistAgent
    request = SpecialistAgent("coding").request("Add a test", (), [])
    assert "patch" not in request.response_schema["properties"]
    assert "new_files" in request.response_schema["required"]
    edit_schema = request.response_schema["$defs"]["LineEdit"]
    assert "old_lines" in edit_schema["required"]
    assert "start_line" not in edit_schema["properties"]
    data = {"summary": "Add test", "confidence": "certain", "sources": [], "edits": [],
            "new_files": [{"path": "test_widget.py", "lines": ["def test_widget(): pass"]}],
            "no_changes_reason": None}
    artifact, reason = validate_output("coding", json.dumps(data), (), lambda path: path == "test_widget.py")
    assert artifact["patch"].startswith("--- /dev/null\n+++ b/test_widget.py")
    assert reason == "Patch proposal requires review"
    with pytest.raises(SpecialistOutputError):
        validate_output("coding", json.dumps(data), (), lambda _: False)


def test_coding_anchors_copied_lines_without_model_line_numbers(tmp_path):
    from myhelper_companion.orchestration.specialists import SpecialistAgent
    from myhelper_companion.repository.scanner import ScanConfig

    snippet = ContextSnippet("calculator.py", 5, 7,
                             "def average(numbers):\n    return sum(numbers) // len(numbers)\n", 1, False)
    data = {"summary": "Fix average", "confidence": "certain", "source_ids": [1],
            "edits": [{"path": "calculator.py",
                       "old_lines": ["    return sum(numbers) // len(numbers)"],
                       "new_lines": ["    return sum(numbers) / len(numbers)"]}],
            "new_files": [], "no_changes_reason": None}
    agent = SpecialistAgent("coding")
    artifact, _ = agent.validate(json.dumps(data), (snippet,), tmp_path, ScanConfig())
    assert "@@ -6,1 +6,1 @@" in artifact["patch"]
    data["edits"][0]["old_lines"] = ["missing"]
    with pytest.raises(SpecialistOutputError, match="old_lines"):
        agent.validate(json.dumps(data), (snippet,), tmp_path, ScanConfig())


def test_copied_edit_recovers_indent_and_rejects_ambiguous_matches():
    from myhelper_companion.orchestration.specialists import resolve_copied_edit

    source = (ContextSnippet("calculator.py", 1, 3,
                             "def average(n):\n    return sum(n) // len(n)\n", 1, False),)
    for copied in ("return sum(n) // len(n)", "2 |     return sum(n) // len(n)"):
        edit = {"path": "calculator.py", "old_lines": [copied],
                "new_lines": ["return sum(n) / len(n)"]}
        resolve_copied_edit(edit, source)
        assert edit["start_line"] == 2
        assert edit["old_lines"] == ["    return sum(n) // len(n)"]
        assert edit["new_lines"] == ["    return sum(n) / len(n)"]
    ambiguous = (ContextSnippet("calculator.py", 1, 3, "return x\n    return x\n", 1, False),)
    with pytest.raises(SpecialistOutputError, match="one location"):
        resolve_copied_edit({"path": "calculator.py", "old_lines": ["return x"],
                             "new_lines": ["return y"]}, ambiguous)


def test_draft_cannot_send_after_task_retry(workspace):
    service, provider, _, pid, _ = workspace
    rid = service.create(pid, "Widget", workflow="engineering")["id"]
    first = service.specialists.prepare(pid, rid)
    old = service.specialists.prepare(pid, rid)
    provider.output = output("research", "uncertain")
    run = service.specialists.send(pid, rid, first["id"], allow_external=False)
    service.review(pid, rid, run["reviews"][0]["id"], approve=False)
    service.retry(pid, rid)
    with pytest.raises(RunConflict):
        service.specialists.send(pid, rid, old["id"], allow_external=False)
    assert len(provider.calls) == 1


def test_new_file_proposals_follow_discovery_policy(workspace):
    _, _, _, _, root = workspace
    (root / ".gitignore").write_text("ignored/\n", encoding="utf-8")
    scanner = RepositoryScanner(root)
    patch = "--- /dev/null\n+++ b/tests/test_widget.py\n@@ -0,0 +1,1 @@\n+def test_widget(): pass\n"
    _validate_patch(patch, (), scanner.allows_new_file)
    assert not (root / "tests").exists()
    for path in ("../escape.py", ".env", ".git/config", "ignored/file.py", "module.py", "C:/x.py"):
        assert not scanner.allows_new_file(path)
        with pytest.raises(ValueError):
            _validate_patch(patch.replace("tests/test_widget.py", path), (), scanner.allows_new_file)


def test_test_patch_and_final_uncertainty_require_review(workspace):
    service, provider, _, pid, _ = workspace
    rid = service.create(pid, "Widget", workflow="engineering")["id"]
    send_next(service, provider, pid, rid, "research")
    send_next(service, provider, pid, rid, "planning")
    run = send_next(service, provider, pid, rid, "coding")
    service.review(pid, rid, run["reviews"][-1]["id"], approve=True)
    draft = service.specialists.prepare(pid, rid)
    provider.output = output("testing")
    provider.output["patch"] = "--- /dev/null\n+++ b/test_widget.py\n@@ -0,0 +1,1 @@\n+def test_widget(): pass\n"
    run = service.specialists.send(pid, rid, draft["id"], allow_external=False)
    assert run["reviews"][-1]["artifact"]["role"] == "testing"
    service.review(pid, rid, run["reviews"][-1]["id"], approve=True)
    draft = service.specialists.prepare(pid, rid)
    provider.output = output("review", "uncertain")
    run = service.specialists.send(pid, rid, draft["id"], allow_external=False)
    assert run["status"] == "queued"
    assert service.review(pid, rid, run["reviews"][-1]["id"], approve=True)["status"] == "succeeded"


def test_api_specialist_flow(workspace):
    service, provider, index, pid, _ = workspace
    token = "test-token-for-specialists-123456"
    headers = {"Authorization": "Bearer " + token}
    with TestClient(create_app(token=token, index=index, providers=provider, orchestrator=service),
                    base_url="http://127.0.0.1") as client:
        base = f"/projects/{pid}/runs"
        assert client.post(base, json={"request": "Widget", "workflow": "engineering"}).status_code == 401
        created = client.post(base, headers=headers, json={"request": "Widget", "workflow": "engineering"})
        rid = created.json()["id"]
        draft = client.post(f"{base}/{rid}/specialists/prepare", headers=headers, json={"terms": ["Widget"]}).json()
        provider.output = output("research")
        sent = client.post(f"{base}/{rid}/specialists/send", headers=headers, json={"draft_id": draft["id"]})
        assert sent.status_code == 200 and sent.json()["tasks"][0]["status"] == "succeeded"


def test_version_five_migration(tmp_path):
    path = tmp_path / "v5.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA application_id = 1296583760")
        connection.execute("PRAGMA user_version = 5")
        connection.execute("CREATE TABLE task_runs (id INTEGER PRIMARY KEY)")
        connection.execute("INSERT INTO task_runs VALUES (1)")
        connection.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY)")
    with Database(path).connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 8
        assert connection.execute("SELECT workflow FROM task_runs").fetchone()[0] == "repository_brief"
