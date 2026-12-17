import asyncio
from contextlib import asynccontextmanager, suppress
import hashlib
import hmac
from datetime import datetime, timezone
from html import escape
import logging
import secrets
import sqlite3
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from authlib.integrations.starlette_client import OAuth
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from myhelper_cloud.config import CloudConfig, validate_url
from myhelper_cloud.store import CloudStore, digest
from myhelper_cloud.teams import TeamStore
from myhelper_cloud.team_routes import register_team_routes


class OIDCClient:
    def __init__(self, config: CloudConfig):
        self.config = config
        oauth = OAuth()
        self.client = oauth.register(
            name="identity", client_id=config.client_id, client_secret=config.client_secret,
            server_metadata_url=config.issuer.rstrip("/") + "/.well-known/openid-configuration",
            client_kwargs={"scope": "openid", "code_challenge_method": "S256"},
        )

    async def metadata(self):
        metadata = await self.client.load_server_metadata()
        if metadata.get("issuer") != self.config.issuer:
            raise ValueError("Unexpected identity issuer")
        for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            validate_url(metadata[key], allow_local=self.config.allow_local)
        algorithms = metadata.get("id_token_signing_alg_values_supported", ["RS256"])
        allowed = [alg for alg in algorithms if alg in ("RS256", "ES256", "PS256")]
        if not allowed:
            raise ValueError("Unsupported identity signing algorithm")
        metadata["id_token_signing_alg_values_supported"] = allowed

    async def begin(self, request: Request):
        await self.metadata()
        return await self.client.authorize_redirect(
            request, self.config.base_url + "/auth/callback", nonce=secrets.token_urlsafe(32))

    async def finish(self, request: Request) -> dict:
        await self.metadata()
        token = await self.client.authorize_access_token(request)
        claims = token.get("userinfo")
        if not token.get("id_token") or not claims or claims.get("iss") != self.config.issuer or not claims.get("sub"):
            raise ValueError("Validated identity required")
        return dict(claims)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class StartPair(StrictModel):
    name: str = Field(min_length=1, max_length=80, pattern=r"^[\w .()\-]+$")


class ClaimPair(StrictModel):
    device_code: str = Field(min_length=32, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")


class RunMetadata(StrictModel):
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    project: str = Field(pattern=r"^[a-f0-9]{32}$")
    workflow: Literal["repository_brief", "engineering"]
    status: Literal["queued", "running", "succeeded", "failed", "interrupted"]
    updated_at: int = Field(ge=0, le=4102444800)


class Snapshot(StrictModel):
    project_count: int = Field(ge=0, le=10_000_000)
    runs: list[RunMetadata] = Field(max_length=200)


def page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse("<!doctype html><html lang='en'><meta charset='utf-8'>"
                        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                        f"<title>{escape(title)} · MyHelper</title><style>"
                        "body{font:16px system-ui;background:#f3f5ef;color:#23382b;max-width:850px;margin:3rem auto;padding:0 1rem}"
                        "section{background:white;border:1px solid #d9e2d5;border-radius:12px;padding:1rem;margin:1rem 0}"
                        "button,input{font:inherit;padding:.5rem;border:1px solid #9aaa9b;border-radius:6px}"
                        "button{cursor:pointer;background:#dceecf}a{color:#356849}li{margin:.5rem 0}"
                        f"</style><header><a href='/'>MyHelper Cloud</a></header><main><h1>{escape(title)}</h1>{body}</main></html>")


def form(action: str, csrf: str, content: str) -> str:
    return (f"<form method='post' action='{action}'><input type='hidden' name='csrf' value='{escape(csrf)}'>"
            f"{content}</form>")


def device_metadata(device: dict) -> str:
    snapshot = device["snapshot"] or {"project_count": 0, "runs": []}
    rows = "".join(f"<li>{escape(r['workflow'])} · {escape(r['status'])} · {r['id'][:8]} · "
                   f"{datetime.fromtimestamp(r['updated_at'], timezone.utc):%Y-%m-%d %H:%M} UTC</li>"
                   for r in snapshot["runs"])
    return f"<p>Last seen: {device['last_seen'] or 'never'} · Projects: {snapshot['project_count']}</p><ul>{rows}</ul>"


class BodyLimit:
    def __init__(self, app, limit=65536):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        chunks, size = [], 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > self.limit:
                return await JSONResponse({"detail": "Request too large"}, status_code=413)(scope, receive, send)
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": b"".join(chunks), "more_body": False}
            return await receive()

        return await self.app(scope, replay, send)


def create_app(config: CloudConfig | None = None, *, store: CloudStore | None = None, oidc=None) -> FastAPI:
    config = config or CloudConfig.from_env()
    store = store or CloudStore(config.database)
    teams = TeamStore(store)
    oidc = oidc or OIDCClient(config)
    @asynccontextmanager
    async def lifespan(_app):
        await asyncio.to_thread(store.purge_inactive)

        async def sweep():
            while True:
                await asyncio.sleep(3600)
                try:
                    await asyncio.to_thread(store.purge_inactive)
                except sqlite3.Error:
                    logging.getLogger(__name__).warning("Cloud retention sweep failed; retrying next hour")

        task = asyncio.create_task(sweep())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="MyHelper Cloud", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(BodyLimit)
    app.add_middleware(SessionMiddleware, secret_key=config.session_secret,
                       session_cookie="__Host-mh_oidc" if config.secure_cookie else "mh_oidc",
                       max_age=600, https_only=config.secure_cookie, same_site="lax")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[urlsplit(config.base_url).hostname])
    cookie = "__Host-mh_session" if config.secure_cookie else "mh_session"

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = ("default-src 'none'; style-src 'unsafe-inline'; "
                                                       "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        if config.secure_cookie:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    def limit(request: Request, category: str, maximum: int):
        ip = request.client.host if request.client else "unknown"
        key = hmac.new(config.session_secret.encode(), (category + ":" + ip).encode(), hashlib.sha256).hexdigest()
        if not store.allow(key, maximum):
            raise HTTPException(429, "Too many requests")

    def session(request: Request) -> dict:
        result = store.read_session(request.cookies.get(cookie, ""))
        if result is None:
            raise HTTPException(401, "Sign in required")
        return result

    async def fields(request: Request) -> tuple[dict, dict]:
        user = session(request)
        origin = request.headers.get("origin")
        if origin and origin != config.base_url:
            raise HTTPException(403, "Invalid origin")
        try:
            values = parse_qs((await request.body()).decode("utf-8"), max_num_fields=8, strict_parsing=True)
        except (ValueError, UnicodeError):
            raise HTTPException(400, "Invalid form") from None
        data = {k: v[0] for k, v in values.items() if len(v) == 1}
        if not secrets.compare_digest(data.get("csrf", "").encode(), user["csrf"].encode()):
            raise HTTPException(403, "Invalid form token")
        return user, data

    @app.get("/login")
    async def login(request: Request):
        limit(request, "login", 30)
        try:
            return await oidc.begin(request)
        except Exception:
            raise HTTPException(502, "Identity provider unavailable") from None

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/auth/callback")
    async def callback(request: Request):
        try:
            claims = await oidc.finish(request)
            if claims.get("iss") != config.issuer or not isinstance(claims.get("sub"), str) or not claims["sub"]:
                raise ValueError("Invalid identity")
        except Exception:
            raise HTTPException(401, "Sign-in could not be verified") from None
        owner = digest(config.issuer + "\0" + claims["sub"])
        store.logout(request.cookies.get(cookie, ""))
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(cookie, store.session(owner), secure=config.secure_cookie, httponly=True,
                            samesite="lax", path="/", max_age=43200)
        request.session.clear()
        return response

    @app.post("/logout")
    async def logout(request: Request):
        await fields(request)
        store.logout(request.cookies.get(cookie, ""))
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie(cookie, path="/", secure=config.secure_cookie, httponly=True, samesite="lax")
        return response

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request):
        user = store.read_session(request.cookies.get(cookie, ""))
        if not user:
            return page("Engineering dashboard", "<p>View paired device metadata.</p><a href='/login'>Sign in</a>")
        body = "<p>Read-only metadata from your paired devices.</p><p><a href='/pair'>Pair a device</a> · <a href='/teams'>Teams</a></p>"
        memberships, shared = teams.list(user["owner"]), teams.shared(user["owner"])
        for device in store.devices(user["owner"]):
            revoke = form("/devices/revoke", user["csrf"],
                          f"<input type='hidden' name='id' value='{escape(device['id'])}'><button>Revoke device</button>")
            sharing = ("<p>Sharing exposes this device's metadata to current and future team members.</p>"
                       if memberships else "")
            for team in memberships:
                enabled = (team["id"], device["id"]) in shared
                label = ("Stop sharing with " if enabled else "Share metadata with ") + team["name"]
                sharing += form("/teams/share", user["csrf"],
                    f"<input type='hidden' name='team' value='{escape(team['id'])}'>"
                    f"<input type='hidden' name='device' value='{escape(device['id'])}'>"
                    f"<input type='hidden' name='enabled' value='{'no' if enabled else 'yes'}'>"
                    f"<button>{escape(label)}</button>")
            body += f"<section><h2>{escape(device['name'])}</h2>{device_metadata(device)}{sharing}{revoke}</section>"
        body += form("/logout", user["csrf"], "<button>Sign out</button>")
        return page("Engineering dashboard", body)

    @app.get("/pair", response_class=HTMLResponse)
    def pair(request: Request):
        user = session(request)
        return page("Pair a device", form("/pair/inspect", user["csrf"],
                    "<label>Code shown by your companion <input name='code' required maxlength='10'></label>"
                    "<button>Inspect device</button>"))

    @app.post("/pair/inspect", response_class=HTMLResponse)
    async def inspect_pair(request: Request):
        limit(request, "inspect", 30)
        user, data = await fields(request)
        code = data.get("code", "").strip().upper()
        name = store.pair_name(code)
        if not name:
            raise HTTPException(404, "Pairing code unavailable")
        content = (f"<p>Allow <strong>{escape(name)}</strong> to publish read-only task metadata?</p>"
                   f"<input type='hidden' name='code' value='{escape(code)}'><button>Approve pairing</button>")
        return page("Confirm device", form("/pair/approve", user["csrf"], content))

    @app.post("/pair/approve")
    async def approve_pair(request: Request):
        limit(request, "approve", 30)
        user, data = await fields(request)
        if not store.approve(data.get("code", "").strip().upper(), user["owner"]):
            raise HTTPException(409, "Pairing code unavailable")
        return RedirectResponse("/", status_code=303)

    @app.post("/devices/revoke")
    async def revoke(request: Request):
        user, data = await fields(request)
        if not store.revoke(user["owner"], data.get("id", "")):
            raise HTTPException(404, "Device not found")
        return RedirectResponse("/", status_code=303)

    @app.post("/device/start")
    def start(request: Request, body: StartPair):
        limit(request, "start", 20)
        code, user_code = store.start_pair(body.name)
        return {"device_code": code, "user_code": user_code, "verification_uri": config.base_url + "/pair",
                "expires_in": 600, "interval": 5}

    @app.post("/device/token")
    def claim(request: Request, body: ClaimPair):
        limit(request, "claim", 120)
        status, token = store.claim(body.device_code)
        if token:
            return {"access_token": token, "token_type": "Bearer"}
        return JSONResponse({"error": {"pending": "authorization_pending", "expired": "expired_token",
                                       "slow_down": "slow_down"}[status]}, status_code=400)

    @app.post("/device/snapshot")
    def snapshot(request: Request, body: Snapshot):
        limit(request, "snapshot", 120)
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer ") or len(auth) > 140 or not store.snapshot(auth[7:], body.model_dump()):
            raise HTTPException(401, "Valid device credential required")
        return {"status": "accepted"}

    register_team_routes(app, teams, session, fields, page, form, limit, device_metadata)
    return app


def app_factory():
    return create_app()
