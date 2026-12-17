import json
import sqlite3

from fastapi.testclient import TestClient
import httpx
import pytest

from myhelper_companion.api import create_app
from myhelper_companion.llm.config import ProviderSettings, ProviderSettingsStore, local_endpoint
from myhelper_companion.llm.credentials import CredentialStoreError, OSCredentialStore
from myhelper_companion.llm.manager import ProviderManager
from myhelper_companion.llm.providers import (
    ChatMessage, ChatRequest, CloudConsentRequired, CredentialMissing,
    ProviderNotConfigured, ProviderProtocolError, ProviderUnavailable,
)
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.storage.database import Database


class FakeCredentials:
    def __init__(self):
        self.value = None
        self.reads = 0

    def get(self):
        self.reads += 1
        return self.value

    def set(self, value):
        self.value = value

    def delete(self):
        self.value = None


@pytest.fixture
def llm(tmp_path):
    database = Database(tmp_path / "index.sqlite3")
    credentials = FakeCredentials()
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path == "/api/show":
            return httpx.Response(200, json={
                "capabilities": ["completion", "tools"], "model_info": {"demo.context_length": 8192}
            })
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={
                "message": {"content": "local answer"}, "done_reason": "stop",
                "prompt_eval_count": 3, "eval_count": 4,
            })
        if request.url.host == "api.openai.com":
            return httpx.Response(200, json={
                "status": "completed",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "cloud answer"}]}],
                "usage": {"input_tokens": 3, "output_tokens": 5},
            })
        raise AssertionError("Unexpected endpoint")

    manager = ProviderManager(ProviderSettingsStore(database), credentials, httpx.MockTransport(handle))
    return manager, credentials, requests, database


def chat():
    return ChatRequest((ChatMessage("user", "private code"),), 100)


def test_local_only_and_capabilities(llm):
    manager, credentials, requests, _ = llm
    with pytest.raises(ProviderNotConfigured):
        manager.chat(chat())
    manager.configure(ProviderSettings("ollama", "demo"))
    caps = manager.capabilities()
    assert caps.context_length == 8192 and caps.supports_tools
    result = manager.chat(chat())
    assert result.text == "local answer" and result.output_tokens == 4
    assert credentials.reads == 0
    assert [r.url.path for r in requests] == ["/api/show", "/api/show", "/api/chat"]
    assert all(r.url.host == "127.0.0.1" for r in requests)
    assert json.loads(requests[-1].content)["stream"] is False


def test_specialist_requests_use_structured_output(llm):
    manager, credentials, requests, _ = llm
    schema = {"type": "object", "properties": {"summary": {"type": "string"}}}
    request = ChatRequest((ChatMessage("user", "Return JSON"),), 100, schema)
    manager.configure(ProviderSettings("ollama", "demo"))
    manager.chat(request)
    assert json.loads(requests[-1].content)["format"] == schema
    manager.configure(ProviderSettings("openai", "demo", external_network_enabled=True))
    credentials.set("test-key")
    manager.chat(request, allow_external=True)
    assert json.loads(requests[-1].content)["text"]["format"]["type"] == "json_object"


def test_cloud_requires_both_settings_and_per_request_consent(llm):
    manager, credentials, requests, _ = llm
    manager.configure(ProviderSettings("openai", "demo"))
    with pytest.raises(CloudConsentRequired):
        manager.chat(chat(), allow_external=True)
    manager.configure(ProviderSettings("openai", "demo", external_network_enabled=True))
    with pytest.raises(CloudConsentRequired):
        manager.chat(chat())
    assert credentials.reads == 0 and requests == []
    with pytest.raises(CredentialMissing):
        manager.chat(chat(), allow_external=True)
    credentials.set("test-key")
    result = manager.chat(chat(), allow_external=True)
    assert result.text == "cloud answer"
    request = requests[0]
    assert request.url == "https://api.openai.com/v1/responses"
    assert request.headers["Authorization"] == "Bearer test-key"
    assert json.loads(request.content)["store"] is False
    assert manager.capabilities(allow_external=True).supports_tools is None


@pytest.mark.parametrize("url", [
    "https://example.com", "http://example.com:11434", "http://192.168.1.1",
    "http://127.0.0.1@evil.example", "http://127.0.0.1/path",
    "http://127.0.0.1?redirect=1", "http://0.0.0.0", "file:///tmp/model",
])
def test_local_endpoint_rejects_non_loopback(url):
    with pytest.raises(ValueError):
        local_endpoint(url)


def test_local_endpoint_normalizes_loopback():
    assert local_endpoint("http://localhost:11434/") == "http://127.0.0.1:11434"
    assert local_endpoint("http://[::1]:11434") == "http://[::1]:11434"


def test_cloud_ollama_models_are_blocked(llm):
    manager, _, requests, _ = llm
    manager.configure(ProviderSettings("ollama", "model:120b-cloud"))
    with pytest.raises(CloudConsentRequired):
        manager.chat(chat(), allow_external=True)
    assert requests == []


def test_remote_ollama_metadata_is_blocked(llm):
    manager, _, _, _ = llm
    manager.transport.transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"remote_host": "https://example.com"})
    )
    manager.configure(ProviderSettings("ollama", "alias"))
    with pytest.raises(CloudConsentRequired):
        manager.chat(chat())


def test_failure_does_not_fall_back_or_expose_response(llm):
    manager, _, _, _ = llm
    calls = []

    def fail(request):
        calls.append(request.url.host)
        return httpx.Response(503, text="sensitive provider error")

    manager.transport.transport = httpx.MockTransport(fail)
    manager.configure(ProviderSettings("ollama", "demo"))
    with pytest.raises(ProviderUnavailable, match="HTTP 503") as error:
        manager.chat(chat(), allow_external=True)
    assert "sensitive" not in str(error.value)
    assert calls == ["127.0.0.1"]
    assert manager.settings.get().provider == "ollama"


def test_redirect_and_invalid_response_are_rejected(llm):
    manager, credentials, _, _ = llm
    manager.configure(ProviderSettings("openai", "demo", external_network_enabled=True))
    credentials.set("test-key")
    manager.transport.transport = httpx.MockTransport(
        lambda request: httpx.Response(307, headers={"Location": "https://example.com"})
    )
    with pytest.raises(ProviderUnavailable, match="307"):
        manager.chat(chat(), allow_external=True)
    manager.transport.transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    with pytest.raises(ProviderProtocolError):
        manager.chat(chat(), allow_external=True)


def test_unsafe_keyring_backend_is_rejected(monkeypatch):
    monkeypatch.setattr("myhelper_companion.llm.credentials.keyring.get_keyring", lambda: object())
    with pytest.raises(CredentialStoreError):
        OSCredentialStore().set("test-key")


def test_migrates_existing_index(tmp_path):
    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA application_id = 1296583760")
        connection.execute("PRAGMA user_version = 1")
        connection.execute("CREATE TABLE projects (id INTEGER PRIMARY KEY, root TEXT UNIQUE, indexed_at_ns INTEGER)")
        connection.execute("CREATE TABLE files (project_id INTEGER, path TEXT, size_bytes INTEGER, suffix TEXT, modified_time_ns INTEGER)")
        connection.execute("INSERT INTO projects VALUES (1, 'existing', 123)")
    store = ProviderSettingsStore(Database(path))
    assert store.get() is None
    store.save(ProviderSettings("ollama", "demo"))
    with Database(path).connect() as connection:
        assert connection.execute("SELECT root FROM projects").fetchone()[0] == "existing"
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 8


def test_provider_api_and_secret_validation(llm):
    manager, credentials, requests, database = llm
    token = "test-token-for-provider-api-1234567890"
    headers = {"Authorization": f"Bearer {token}"}
    app = create_app(token=token, index=RepositoryIndexer(database), providers=manager)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/llm/config").status_code == 401
        assert client.get("/llm/config", headers=headers).json() is None
        bad = client.put("/llm/credentials/openai", headers=headers, json={"api_key": ["secret"]})
        assert bad.status_code == 422 and "secret" not in bad.text
        assert client.put("/llm/credentials/openai", headers=headers, json={"api_key": "test-key"}).status_code == 204
        assert credentials.value == "test-key"
        config = {"provider": "openai", "model": "demo", "external_network_enabled": True}
        assert client.put("/llm/config", headers=headers, json=config).status_code == 200
        request = {"messages": [{"role": "user", "content": "private code"}]}
        assert client.post("/llm/chat", headers=headers, json=request).status_code == 403
        assert requests == []
        request["allow_external"] = True
        response = client.post("/llm/chat", headers=headers, json=request)
        assert response.status_code == 200 and response.json()["text"] == "cloud answer"
        assert client.delete("/llm/credentials/openai", headers=headers).status_code == 204
        assert credentials.value is None
