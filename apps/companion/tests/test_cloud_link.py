import json

import httpx
import pytest

from myhelper_companion.cloud_link import pair, server_origin, snapshot
from myhelper_companion.orchestration.service import Orchestrator
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.storage.database import Database


def test_snapshot_contains_only_pseudonymous_metadata(tmp_path):
    root = tmp_path / "private-project-name"
    root.mkdir()
    (root / "secret.py").write_text("private source", encoding="utf-8")
    index = RepositoryIndexer(Database(tmp_path / "index.sqlite3"))
    index.refresh(root)
    project_id = index.register(root).id
    Orchestrator(index).create(project_id, "private task request", workflow="engineering")
    data = snapshot(index.database, "device-token")
    assert data["project_count"] == 1 and len(data["runs"]) == 1
    assert set(data["runs"][0]) == {"id", "project", "workflow", "status", "updated_at"}
    assert len(data["runs"][0]["id"]) == 32
    assert data == snapshot(index.database, "device-token")
    assert data["runs"][0]["id"] != snapshot(index.database, "other-token")["runs"][0]["id"]
    encoded = json.dumps(data)
    assert all(value not in encoded for value in (str(root), "private-project-name", "secret.py", "private source", "private task request"))


def test_pairing_polls_and_stores_only_in_credentials():
    class Credentials:
        value = None
        def get(self): return self.value
        def set(self, value): self.value = value
    credentials = Credentials()
    calls = []
    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/device/start":
            return httpx.Response(200, json={"device_code": "d" * 43, "user_code": "ABCDEFG234",
                "verification_uri": "https://cloud.example/pair", "interval": 5, "expires_in": 600})
        if calls.count("/device/token") == 1:
            return httpx.Response(400, json={"error": "authorization_pending"})
        return httpx.Response(200, json={"access_token": "t" * 43})
    now = [0]
    def sleep(seconds): now[0] += seconds
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        pair(client, "https://cloud.example", "Laptop", credentials, sleep=sleep, monotonic=lambda: now[0])
    assert calls == ["/device/start", "/device/token", "/device/token"]
    assert credentials.value == "t" * 43
    assert server_origin("http://localhost:8000", True) == "http://localhost:8000"
    for url in ("http://example.com", "https://user:pass@example.com", "https://example.com/path"):
        with pytest.raises(ValueError): server_origin(url, True)
