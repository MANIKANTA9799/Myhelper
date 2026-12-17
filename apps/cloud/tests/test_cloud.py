import base64
import json
import re
import time
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest

pytest.importorskip("authlib")
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from myhelper_cloud.app import OIDCClient, create_app
from myhelper_cloud.config import CloudConfig, validate_url
from myhelper_cloud.store import CloudStore, digest


@pytest.fixture
def config(tmp_path):
    return CloudConfig("http://localhost:8000", "https://identity.example", "client", "secret",
                       "session-secret-" + "a" * 40, tmp_path / "cloud.sqlite3", allow_local=True)


class FakeIdentity:
    async def begin(self, request):
        from fastapi.responses import RedirectResponse
        request.session["state"] = "test-state"
        return RedirectResponse("/auth/callback?state=test-state&subject=" + request.query_params.get("subject", "alice"))

    async def finish(self, request):
        if request.session.pop("state", None) != request.query_params.get("state"):
            raise ValueError("State mismatch")
        return {"iss": "https://identity.example", "sub": request.query_params["subject"]}


def login(client, subject="alice"):
    result = client.get("/login", params={"subject": subject})
    assert result.status_code == 200 and "Engineering dashboard" in result.text
    return re.search(r"name='csrf' value='([^']+)'", result.text).group(1)


def test_pair_publish_isolation_revoke_and_csrf(config):
    app = create_app(config, oidc=FakeIdentity())
    with TestClient(app, base_url=config.base_url) as alice, TestClient(app, base_url=config.base_url) as bob:
        start = alice.post("/device/start", json={"name": "Laptop"}).json()
        assert alice.post("/device/token", json={"device_code": start["device_code"]}).json()["error"] == "authorization_pending"
        csrf = login(alice)
        assert alice.post("/pair/inspect", data={"code": start["user_code"]}).status_code == 403
        assert alice.post("/pair/inspect", data={"csrf": csrf, "code": start["user_code"]},
                          headers={"Origin": "https://evil.example"}).status_code == 403
        assert "Laptop" in alice.post("/pair/inspect", data={"csrf": csrf, "code": start["user_code"]}).text
        assert alice.post("/pair/approve", data={"csrf": csrf, "code": start["user_code"]}).status_code == 200
        # Advance the polling clock without sleeping.
        store = CloudStore(config.database)
        with store.transaction() as db:
            db.execute("UPDATE pairing SET last_poll = 0")
        token = alice.post("/device/token", json={"device_code": start["device_code"]}).json()["access_token"]
        assert alice.post("/device/token", json={"device_code": start["device_code"]}).json()["error"] == "expired_token"
        payload = {"project_count": 1, "runs": [{"id": "a" * 32, "project": "b" * 32,
                   "workflow": "engineering", "status": "succeeded", "updated_at": 1700000000}]}
        auth = {"Authorization": "Bearer " + token}
        assert alice.post("/device/snapshot", json=payload).status_code == 401
        assert alice.post("/device/snapshot", json=payload, headers=auth).status_code == 200
        assert alice.post("/device/snapshot", json={**payload, "source": "secret"}, headers=auth).status_code == 422
        assert "Laptop" in alice.get("/").text
        bob_csrf = login(bob, "bob")
        assert "Laptop" not in bob.get("/").text
        device = store.devices(digest(config.issuer + chr(0) + "alice"))
        assert len(device) == 1
        assert bob.post("/devices/revoke", data={"csrf": bob_csrf, "id": device[0]["id"]}).status_code == 404
        assert alice.post("/devices/revoke", data={"csrf": csrf, "id": device[0]["id"]}).status_code == 200
        assert alice.post("/device/snapshot", json=payload, headers=auth).status_code == 401
        assert alice.post("/logout", data={"csrf": csrf}).status_code == 200
        assert "Sign in" in alice.get("/").text


def test_expiry_rate_limits_and_input(config):
    now = [1000]
    store = CloudStore(config.database, clock=lambda: now[0])
    code, user = store.start_pair("Device")
    assert store.claim(code)[0] == "pending"
    assert store.claim(code)[0] == "slow_down"
    assert store.allow("ip", 1) and not store.allow("ip", 1)
    now[0] += 601
    assert store.claim(code)[0] == "expired" and not store.approve(user, "owner")
    assert store.allow("ip", 1)
    with TestClient(create_app(config, store=store, oidc=FakeIdentity()), base_url=config.base_url) as client:
        assert client.post("/device/start", json={"name": "../secret"}).status_code == 422
        assert client.post("/device/start", content=b"x" * 65537).status_code == 413
        assert client.get("/", headers={"Host": "evil.example"}).status_code == 400
    with pytest.raises(ValueError):
        validate_url("http://example.com", allow_local=True)
    with pytest.raises(ValueError):
        validate_url("https://user:password@example.com")
    with pytest.raises(ValueError):
        validate_url("HTTPS://example.com")


def test_https_session_cookies_are_secure(config):
    secure = CloudConfig("https://cloud.example", config.issuer, config.client_id, config.client_secret,
                         config.session_secret, config.database)
    with TestClient(create_app(secure, oidc=FakeIdentity()), base_url=secure.base_url,
                    follow_redirects=False) as client:
        login_response = client.get("/login")
        assert "__Host-mh_oidc=" in login_response.headers["set-cookie"]
        callback = client.get(login_response.headers["location"])
        cookie = next(v for v in callback.headers.get_list("set-cookie") if "__Host-mh_session=" in v)
        assert all(flag in cookie for flag in ("Secure", "HttpOnly", "SameSite=lax", "Path=/"))
        assert callback.headers["cache-control"] == "no-store"
        assert "strict-transport-security" in callback.headers


def test_real_oidc_validates_signed_token_nonce_audience_and_state(config, monkeypatch):
    oidc = OIDCClient(config)
    metadata = {"issuer": config.issuer, "authorization_endpoint": "https://identity.example/authorize",
                "token_endpoint": "https://identity.example/token", "jwks_uri": "https://identity.example/keys",
                "id_token_signing_alg_values_supported": ["RS256"]}
    monkeypatch.setattr(oidc.client, "load_server_metadata", AsyncMock(return_value=metadata))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    def b64(data):
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()
    def integer(n):
        return b64(n.to_bytes((n.bit_length() + 7) // 8, "big"))
    numbers = key.public_key().public_numbers()
    jwks = {"keys": [{"kty": "RSA", "kid": "test", "alg": "RS256", "n": integer(numbers.n), "e": integer(numbers.e)}]}
    monkeypatch.setattr(oidc.client, "fetch_jwk_set", AsyncMock(return_value=jwks))
    def sign(nonce, aud):
        head = b64(json.dumps({"alg": "RS256", "kid": "test"}).encode())
        body = b64(json.dumps({"iss": config.issuer, "sub": "alice", "aud": aud, "nonce": nonce,
                               "iat": int(time.time()), "exp": int(time.time()) + 300}).encode())
        content = head + "." + body
        return content + "." + b64(key.sign(content.encode(), padding.PKCS1v15(), hashes.SHA256()))
    with TestClient(create_app(config, oidc=oidc), base_url=config.base_url, follow_redirects=False) as client:
        def begin():
            response = client.get("/login")
            params = parse_qs(urlsplit(response.headers["location"]).query)
            assert params["code_challenge_method"] == ["S256"] and params["code_challenge"]
            return params["state"][0], params["nonce"][0]
        state, nonce = begin()
        monkeypatch.setattr(oidc.client, "fetch_access_token", AsyncMock(return_value={
            "access_token": "unused", "id_token": sign(nonce, config.client_id)}))
        assert client.get("/auth/callback", params={"state": state, "code": "code"}).status_code == 303
        state, nonce = begin()
        monkeypatch.setattr(oidc.client, "fetch_access_token", AsyncMock(return_value={
            "access_token": "unused", "id_token": sign(nonce, "wrong-audience")}))
        assert client.get("/auth/callback", params={"state": state, "code": "code"}).status_code == 401
        state, nonce = begin()
        monkeypatch.setattr(oidc.client, "fetch_access_token", AsyncMock(return_value={
            "access_token": "unused", "id_token": sign("wrong-nonce", config.client_id)}))
        assert client.get("/auth/callback", params={"state": state, "code": "code"}).status_code == 401
        state, nonce = begin()
        assert client.get("/auth/callback", params={"state": "wrong", "code": "code"}).status_code == 401
