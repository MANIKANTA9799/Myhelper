import json

from fastapi.testclient import TestClient
import pytest

from myhelper_companion.api import create_app
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.storage.database import Database

TOKEN = "test-token-for-local-api-1234567890"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def api(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    index = RepositoryIndexer(Database(tmp_path / "data" / "index.sqlite3"))
    with TestClient(create_app(token=TOKEN, index=index), base_url="http://127.0.0.1") as client:
        yield client, root


def test_authentication_host_and_schema(api):
    client, _ = api
    assert client.get("/health").status_code == 401
    assert client.get("/health", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/health", headers={**AUTH, "Host": "evil.example"}).status_code == 400
    assert client.get("/health", headers=AUTH).json() == {"status": "ok"}
    assert client.get("/openapi.json").status_code == 401
    schema = client.get("/openapi.json", headers=AUTH).json()
    assert "/projects/{project_id}/context" in schema["paths"]
    assert client.get("/docs", headers=AUTH).status_code == 404
    with pytest.raises(ValueError):
        create_app(token="short")


def test_project_lifecycle(api):
    client, root = api
    (root / "app.py").write_text("first\nTarget()\nlast\n", encoding="utf-8")
    (root / ".env").write_text("Target=secret", encoding="utf-8")
    response = client.post("/projects", json={"root": str(root)}, headers=AUTH)
    assert response.status_code == 201
    project = response.json()
    project_id = project["id"]
    assert project["indexed_at_ns"] is None
    assert client.post("/projects", json={"root": str(root)}, headers=AUTH).json()["id"] == project_id
    assert client.get("/projects", headers=AUTH).json()[0]["id"] == project_id
    assert client.get(f"/projects/{project_id}", headers=AUTH).status_code == 200
    assert client.post(f"/projects/{project_id}/search", json={"query": "Target"}, headers=AUTH).status_code == 409

    indexed = client.post(f"/projects/{project_id}/index", headers=AUTH)
    assert indexed.status_code == 200
    assert indexed.json()["added"] == 1
    assert isinstance(indexed.json()["indexed_at_ns"], str)
    assert client.get(f"/projects/{project_id}", headers=AUTH).json()["file_count"] == 1
    found = client.post(f"/projects/{project_id}/search",
                        json={"query": "Target", "mode": "content"}, headers=AUTH)
    assert found.status_code == 200
    assert [(hit["path"], hit["line_number"]) for hit in found.json()["hits"]] == [("app.py", 2)]
    context = client.post(f"/projects/{project_id}/context",
                          json={"terms": ["Target"], "budget_chars": 1000}, headers=AUTH)
    assert context.status_code == 200
    body = context.json()
    assert len(body["context"]) == body["used_chars"] <= body["budget_chars"]
    assert json.loads(body["context"])["sources"][0]["path"] == "app.py"


def test_invalid_requests_and_missing_projects(api):
    client, root = api
    assert client.post("/projects", json={"root": "relative"}, headers=AUTH).status_code == 422
    assert client.post("/projects", json={"root": str(root / "missing")}, headers=AUTH).status_code == 409
    assert client.get("/projects/999", headers=AUTH).status_code == 404
    assert client.post("/projects/999/index", headers=AUTH).status_code == 404
    project_id = client.post("/projects", json={"root": str(root)}, headers=AUTH).json()["id"]
    assert client.post(f"/projects/{project_id}/search",
                       json={"query": "x", "root": str(root.parent)}, headers=AUTH).status_code == 422
    assert client.post(f"/projects/{project_id}/context",
                       json={"terms": [], "budget_chars": 1}, headers=AUTH).status_code == 422
    assert client.get("/projects?limit=0", headers=AUTH).status_code == 422


def test_missing_registered_root_does_not_refresh(api):
    client, root = api
    (root / "app.py").write_text("Target", encoding="utf-8")
    project_id = client.post("/projects", json={"root": str(root)}, headers=AUTH).json()["id"]
    assert client.post(f"/projects/{project_id}/index", headers=AUTH).status_code == 200
    root.rename(root.with_name("moved"))
    response = client.post(f"/projects/{project_id}/index", headers=AUTH)
    assert response.status_code == 409
    assert str(root) not in response.text
    assert client.get(f"/projects/{project_id}", headers=AUTH).json()["file_count"] == 1


def test_replaced_root_link_is_rejected(api):
    client, root = api
    project_id = client.post("/projects", json={"root": str(root)}, headers=AUTH).json()["id"]
    moved = root.with_name("moved")
    root.rename(moved)
    try:
        root.symlink_to(moved, target_is_directory=True)
    except (OSError, NotImplementedError) as error:
        pytest.skip(f"Symlinks unavailable: {error}")
    assert client.post(f"/projects/{project_id}/index", headers=AUTH).status_code == 409
    assert len(client.get("/projects", headers=AUTH).json()) == 1


def test_expected_root_guard_without_symlink_permissions(tmp_path):
    from myhelper_companion.repository.context import RepositoryContextBuilder
    from myhelper_companion.repository.indexer import ProjectRootChangedError
    from myhelper_companion.repository.search import RepositorySearcher

    root = tmp_path / "project"
    root.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    index = RepositoryIndexer(Database(tmp_path / "index.sqlite3"))
    index.refresh(root)
    with pytest.raises(ProjectRootChangedError):
        index.refresh(other, expected_root=root)
    with pytest.raises(ProjectRootChangedError):
        RepositorySearcher(index).search(other, "x", expected_root=root)
    with pytest.raises(ProjectRootChangedError):
        RepositoryContextBuilder(index).build(other, ["x"], expected_root=root)
