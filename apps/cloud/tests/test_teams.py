from concurrent.futures import ThreadPoolExecutor
import re

import pytest

pytest.importorskip("authlib")
from fastapi.testclient import TestClient
from fastapi.responses import RedirectResponse
from myhelper_cloud.app import create_app
from myhelper_cloud.config import CloudConfig
from myhelper_cloud.store import CloudStore, digest
from myhelper_cloud.teams import TeamError, TeamStore


class Identity:
    async def begin(self, request):
        request.session["state"] = "ok"
        return RedirectResponse("/auth/callback?subject=" + request.query_params["subject"])

    async def finish(self, request):
        if request.session.pop("state", None) != "ok":
            raise ValueError()
        return {"iss": "https://identity.example", "sub": request.query_params["subject"]}


@pytest.fixture
def cloud(tmp_path):
    config = CloudConfig("http://localhost:8000", "https://identity.example", "client", "secret",
                         "a" * 40, tmp_path / "cloud.sqlite3", allow_local=True)
    store = CloudStore(config.database)
    return config, store, TeamStore(store), create_app(config, store=store, oidc=Identity())


def login(client, subject):
    result = client.get("/login", params={"subject": subject}, follow_redirects=True)
    assert result.status_code == 200
    return re.search(r"name='csrf' value='([^']+)'", result.text).group(1)


def test_team_sharing_requires_owner_consent_and_membership(cloud):
    config, store, teams, app = cloud
    with TestClient(app, base_url=config.base_url, follow_redirects=False) as alice, \
         TestClient(app, base_url=config.base_url, follow_redirects=False) as bob, \
         TestClient(app, base_url=config.base_url, follow_redirects=False) as outsider:
        ac, bc, oc = login(alice, "alice"), login(bob, "bob"), login(outsider, "outsider")
        assert alice.post("/teams/create", data={"name": "Engineering"}).status_code == 403
        result = alice.post("/teams/create", data={"csrf": ac, "name": "Engineering"})
        assert result.status_code == 303
        path = result.headers["location"]
        team = path.split("/")[-1]
        assert outsider.get(path).status_code == 404
        code_page = alice.post("/teams/invite", data={"csrf": ac, "team": team})
        code = re.search(r"<code>([^<]+)</code>", code_page.text).group(1)
        assert bob.post("/teams/join/inspect", data={"csrf": bc, "code": code}).status_code == 200
        assert bob.post("/teams/join", data={"csrf": bc, "code": code}).status_code == 303
        assert outsider.post("/teams/join", data={"csrf": oc, "code": code}).status_code == 404
        assert bob.post("/teams/invite", data={"csrf": bc, "team": team}).status_code == 404

        bob_owner = digest(config.issuer + chr(0) + "bob")
        device_code, code = store.start_pair("Bob laptop")
        assert store.approve(code, bob_owner)
        _, token = store.claim(device_code)
        device_id = store.devices(bob_owner)[0]["id"]
        payload = {"project_count": 1, "runs": [{"id": "a" * 32, "project": "b" * 32,
                    "workflow": "engineering", "status": "running", "updated_at": 1700000000}]}
        assert store.snapshot(token, payload)
        assert "Bob laptop" not in alice.get(path).text
        assert alice.post("/teams/share", data={"csrf": ac, "team": team, "device": device_id, "enabled": "yes"}).status_code == 404
        assert bob.post("/teams/share", data={"csrf": bc, "team": team, "device": device_id, "enabled": "yes"}).status_code == 303
        assert "Bob laptop" in alice.get(path).text and "running" in alice.get(path).text
        assert outsider.get(path).status_code == 404
        detail = teams.detail(team, digest(config.issuer + chr(0) + "alice"))
        member = next(m["id"] for m in detail["members"] if not m["is_owner"])
        assert bob.post("/teams/remove", data={"csrf": bc, "team": team, "member": member}).status_code == 404
        assert alice.post("/teams/remove", data={"csrf": ac, "team": team, "member": member}).status_code == 303
        assert bob.get(path).status_code == 404 and "Bob laptop" not in alice.get(path).text
        assert store.snapshot(token, payload)
        assert not teams.shared(bob_owner)
        assert alice.post("/teams/delete", data={"csrf": ac, "team": team, "confirmation": "wrong"}).status_code == 409
        assert alice.post("/teams/delete", data={"csrf": ac, "team": team, "confirmation": "Engineering"}).status_code == 303
        assert alice.get(path).status_code == 404


def test_invites_expire_and_only_one_concurrent_join_wins(tmp_path):
    now = [1000]
    store = CloudStore(tmp_path / "cloud.sqlite3", clock=lambda: now[0])
    teams = TeamStore(store)
    team = teams.create("owner", "Team")
    code = teams.invite(team, "owner")
    def join(owner):
        try:
            teams.join(code, owner)
            return True
        except TeamError:
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(join, ["one", "two"])) == [False, True]
    expired = teams.invite(team, "owner")
    now[0] += 86401
    with pytest.raises(TeamError):
        teams.join(expired, "three")
    with pytest.raises(TeamError):
        teams.invite(team, "one")


def test_leave_unshare_cancel_and_device_revocation(tmp_path):
    store = CloudStore(tmp_path / "cloud.sqlite3")
    teams = TeamStore(store)
    team = teams.create("owner", "Team")
    code = teams.invite(team, "owner")
    invite_id = teams.detail(team, "owner")["invites"][0]["id"]
    assert teams.cancel_invite(team, "owner", invite_id)
    with pytest.raises(TeamError):
        teams.join(code, "member")
    teams.join(teams.invite(team, "owner"), "member")
    code, user_code = store.start_pair("Device")
    assert store.approve(user_code, "member")
    assert store.claim(code)[0] == "approved"
    device = store.devices("member")[0]["id"]
    teams.share(team, "member", device, True)
    teams.share(team, "member", device, False)
    assert not teams.detail(team, "owner")["devices"]
    teams.share(team, "member", device, True)
    teams.leave(team, "member")
    teams.join(teams.invite(team, "owner"), "member")
    assert not teams.detail(team, "owner")["devices"]
    teams.share(team, "member", device, True)
    assert store.revoke("member", device)
    assert not teams.detail(team, "owner")["devices"]
    with pytest.raises(TeamError):
        teams.share(team, "member", device, True)
