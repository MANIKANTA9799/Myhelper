"""Explicit, outbound-only publishing of pseudonymous run metadata."""
import argparse
import hashlib
import hmac
import re
import sys
import time

import httpx

from myhelper_companion.llm.credentials import CredentialStoreError, OSCredentialStore
from myhelper_companion.storage.database import Database


def server_origin(value: str, allow_local: bool = False) -> str:
    from urllib.parse import urlsplit
    if any(c.isspace() or ord(c) < 32 for c in value):
        raise ValueError("Invalid cloud URL characters")
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise ValueError("Invalid cloud URL") from None
    local = url.hostname in ("localhost", "127.0.0.1", "::1")
    if (not value.startswith(url.scheme + "://") or not url.hostname or url.username is not None or url.password is not None or url.query or url.fragment
            or url.path not in ("", "/") or not (url.scheme == "https" or (allow_local and local and url.scheme == "http"))
            or (port is not None and not 1 <= port <= 65535)):
        raise ValueError("Use an HTTPS cloud origin")
    return value.rstrip("/")


class CloudCredentialStore(OSCredentialStore):
    def __init__(self, origin: str):
        self.ACCOUNT = "cloud:" + hashlib.sha256(origin.encode()).hexdigest()


def snapshot(database: Database, token: str) -> dict:
    def pseudonym(kind: str, identifier: int) -> str:
        return hmac.new(token.encode(), f"{kind}:{identifier}".encode(), hashlib.sha256).hexdigest()[:32]

    with database.connect() as db:
        db.execute("BEGIN")
        try:
            count = db.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
            rows = db.execute("SELECT id, project_id, workflow, status, updated_at_ns FROM task_runs "
                              "ORDER BY updated_at_ns DESC, id DESC LIMIT 200").fetchall()
            return {"project_count": count, "runs": [
                {"id": pseudonym("run", row["id"]), "project": pseudonym("project", row["project_id"]),
                 "workflow": row["workflow"], "status": row["status"], "updated_at": row["updated_at_ns"] // 1_000_000_000}
                for row in rows]}
        finally:
            db.rollback()


def pair(client: httpx.Client, origin: str, name: str, credentials: CloudCredentialStore,
         *, sleep=time.sleep, monotonic=time.monotonic):
    if credentials.get():
        raise ValueError("Already paired. Revoke the old device and use forget before pairing again")
    response = client.post(origin + "/device/start", json={"name": name})
    response.raise_for_status()
    data = response.json()
    if data.get("verification_uri") != origin + "/pair" or not re.fullmatch(r"[A-Z2-9]{10}", data.get("user_code", "")):
        raise ValueError("Unexpected pairing response")
    code = data["device_code"]
    print(f"Open {origin}/pair after signing in. Confirm code {data['user_code']}.", flush=True)
    interval = max(5, min(60, int(data["interval"])))
    deadline = monotonic() + min(600, int(data["expires_in"]))
    while monotonic() + interval < deadline:
        sleep(interval)
        response = client.post(origin + "/device/token", json={"device_code": code})
        result = response.json()
        if response.status_code == 200:
            token = result.get("access_token", "")
            if not re.fullmatch(r"[A-Za-z0-9_-]{40,128}", token):
                raise ValueError("Unexpected device credential")
            credentials.set(token)
            print("Paired. Device credential saved in the OS credential store.")
            return
        if result.get("error") == "slow_down":
            interval += 5
        elif result.get("error") != "authorization_pending":
            raise ValueError("Pairing expired or was rejected")
    raise ValueError("Pairing expired")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True, help="Cloud HTTPS origin")
    parser.add_argument("--allow-local-http", action="store_true", help="Permit loopback HTTP for development")
    commands = parser.add_subparsers(dest="command", required=True)
    pairing = commands.add_parser("pair")
    pairing.add_argument("--name", default="MyHelper device")
    sync = commands.add_parser("sync")
    sync.add_argument("--database", help="Local companion database")
    sync.add_argument("--once", action="store_true")
    sync.add_argument("--interval", type=int, default=30)
    commands.add_parser("forget", help="Remove the local credential after revoking the device online")
    args = parser.parse_args()
    try:
        origin = server_origin(args.server, args.allow_local_http)
        credentials = CloudCredentialStore(origin)
        if args.command == "forget":
            credentials.delete()
            print("Local credential removed. Revoke the device in the cloud dashboard if still paired.")
            return
        with httpx.Client(timeout=15, follow_redirects=False) as client:
            if args.command == "pair":
                pair(client, origin, args.name, credentials)
                return
            if args.interval < 30:
                raise ValueError("Sync interval must be at least 30 seconds")
            token = credentials.get()
            if not token:
                raise ValueError("Pair this device first")
            from pathlib import Path
            database = Database(Path(args.database) if args.database else None)
            while True:
                response = client.post(origin + "/device/snapshot", json=snapshot(database, token),
                                       headers={"Authorization": "Bearer " + token})
                response.raise_for_status()
                print("Metadata published.", flush=True)
                if args.once:
                    break
                time.sleep(args.interval)
    except KeyboardInterrupt:
        return
    except (ValueError, CredentialStoreError, httpx.HTTPError, OSError):
        print("Cloud operation failed. Check the server, pairing and OS credential store.", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
