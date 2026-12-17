from fastapi.testclient import TestClient
import pytest

from myhelper_companion.__main__ import create_web_app
from myhelper_companion.api import create_app
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.storage.database import Database


def test_static_workspace_and_api_share_origin(tmp_path):
    web = tmp_path / "dist"
    web.mkdir()
    (web / "index.html").write_text("<h1>Workspace</h1>", encoding="utf-8")
    token = "test-token-for-web-preview-123456"
    api = create_app(token=token, index=RepositoryIndexer(Database(tmp_path / "db.sqlite3")))
    with TestClient(create_web_app(api, web), base_url="http://127.0.0.1") as client:
        page = client.get("/")
        assert page.status_code == 200
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert client.get("/api/health").status_code == 401
        headers = {"Authorization": "Bearer " + token}
        assert client.get("/api/health", headers=headers).status_code == 200
        invalid = client.put("/api/llm/credentials/openai", headers=headers, json={"api_key": ["secret"]})
        assert invalid.status_code == 422 and "secret" not in invalid.text
        assert client.get("/", headers={"Host": "evil.example"}).status_code == 400


def test_static_directory_requires_index(tmp_path):
    with pytest.raises(ValueError, match="index.html"):
        create_web_app(create_app(token="test-token-for-web-preview-123456"), tmp_path)
