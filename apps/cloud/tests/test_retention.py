import pytest

pytest.importorskip("authlib")
from fastapi.testclient import TestClient

from myhelper_cloud.app import create_app
from myhelper_cloud.config import CloudConfig
from myhelper_cloud.private_staging import validate
from myhelper_cloud.store import CloudStore, DEVICE_RETENTION_SECONDS
from myhelper_cloud.teams import TeamStore


def pair(store, owner, name):
    code, user_code = store.start_pair(name)
    assert store.approve(user_code, owner)
    status, token = store.claim(code)
    assert status == "approved"
    return token, next(d["id"] for d in store.devices(owner) if d["name"] == name)


def test_expiry_removes_metadata_credentials_and_shares(tmp_path):
    now = [1_000_000]
    store = CloudStore(tmp_path / "cloud.sqlite3", clock=lambda: now[0])
    teams = TeamStore(store)
    old_token, old_id = pair(store, "alice", "Old")
    unused_token, _ = pair(store, "alice", "Never published")
    live_token, live_id = pair(store, "alice", "Active")
    team = teams.create("alice", "Team")
    teams.share(team, "alice", old_id, True)
    teams.share(team, "alice", live_id, True)
    payload = {"project_count": 1, "runs": []}
    assert store.snapshot(old_token, payload)
    now[0] += DEVICE_RETENTION_SECONDS - 1
    assert store.snapshot(live_token, payload)
    now[0] += 1
    # An expired token cannot revive its device, even before the hourly sweep.
    assert not store.snapshot(old_token, payload)
    assert not store.snapshot(unused_token, payload)
    assert store.snapshot(live_token, payload)
    assert [d["id"] for d in store.devices("alice")] == [live_id]
    assert teams.shared("alice") == {(team, live_id)}
    with store.transaction(maintenance=False) as db:
        assert db.execute("SELECT COUNT(*) FROM devices").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM device_shares").fetchone()[0] == 1


def test_sweep_and_revocation_delete_rows(tmp_path):
    now = [1_000_000]
    store = CloudStore(tmp_path / "cloud.sqlite3", clock=lambda: now[0])
    teams = TeamStore(store)
    token, device_id = pair(store, "alice", "Laptop")
    team = teams.create("alice", "Team")
    teams.share(team, "alice", device_id, True)
    assert not store.revoke("bob", device_id)
    assert store.revoke("alice", device_id)
    assert not store.snapshot(token, {})
    with store.transaction(maintenance=False) as db:
        assert db.execute("SELECT COUNT(*) FROM device_shares").fetchone()[0] == 0
    token, _ = pair(store, "alice", "Second")
    store.session("alice")
    now[0] += DEVICE_RETENTION_SECONDS
    assert store.purge_inactive() == 1
    assert not store.snapshot(token, {})
    with store.transaction(maintenance=False) as db:
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0


def test_health_and_staging_configuration(tmp_path):
    config = CloudConfig("https://localhost:8443", "https://identity.example", "client", "secret",
                         "a" * 40, tmp_path / "cloud.sqlite3")
    with TestClient(create_app(config), base_url=config.base_url) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    with pytest.raises(ValueError, match="separate TLS"):
        validate(config, cert, key)
    public = CloudConfig("https://public.example:8443", config.issuer, "client", "secret",
                         "a" * 40, config.database)
    with pytest.raises(ValueError, match="localhost"):
        validate(public, cert, key)
    relative = CloudConfig(config.base_url, config.issuer, "client", "secret", "a" * 40,
                           type(tmp_path)("relative.sqlite3"))
    with pytest.raises(ValueError, match="absolute"):
        validate(relative, cert, key)
