from fastapi.testclient import TestClient

from myhelper_companion.api import create_app
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.storage.database import Database


def test_overview_is_authenticated_scoped_and_bounded(tmp_path):
    root = tmp_path / "project"
    other = tmp_path / "other"
    root.mkdir()
    other.mkdir()
    (root / "README").write_text("private source content", encoding="utf-8")
    for number in range(12):
        directory = root / f"dir{number:02}"
        directory.mkdir()
        (directory / "file.py").write_text("private source content", encoding="utf-8")
    (other / "secret.txt").write_text("other project", encoding="utf-8")
    index = RepositoryIndexer(Database(tmp_path / "data" / "index.sqlite3"))
    token = "test-overview-token-123456789012345"
    auth = {"Authorization": f"Bearer {token}"}
    with TestClient(create_app(token=token, index=index), base_url="http://127.0.0.1") as client:
        project_id = client.post("/projects", json={"root": str(root)}, headers=auth).json()["id"]
        other_id = client.post("/projects", json={"root": str(other)}, headers=auth).json()["id"]
        path = f"/projects/{project_id}/overview"
        assert client.get(path).status_code == 401
        assert client.get("/projects/999/overview", headers=auth).status_code == 404
        empty = client.get(path, headers=auth).json()
        assert empty["indexed_at_ns"] is None and empty["file_count"] == 0
        for item in (project_id, other_id):
            assert client.post(f"/projects/{item}/index", headers=auth).status_code == 200
        response = client.get(path, headers=auth)
        assert response.status_code == 200
        overview = response.json()
        assert overview["file_count"] == 13 and overview["indexed_at_ns"]
        assert len(overview["directories"]) == 11
        assert sum(node["file_count"] for node in overview["directories"]) == 13
        assert overview["directories"][-1]["label"] == "Other directories"
        assert overview["file_types"] == [{"suffix": ".py", "count": 12}, {"suffix": "(no extension)", "count": 1}]
        assert "private source content" not in response.text and "secret.txt" not in response.text
        assert client.get(f"/projects/{other_id}/overview", headers=auth).json()["file_count"] == 1
