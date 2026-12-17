from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import secrets
import sqlite3
import time
import uuid

DEVICE_RETENTION_SECONDS = 30 * 24 * 60 * 60


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class CloudStore:
    """Single-instance SQLite store. Tokens are stored only as hashes."""

    def __init__(self, path: Path, clock=time.time):
        self.path, self.clock = path, clock
        self._ready = False
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY, owner TEXT NOT NULL, csrf TEXT NOT NULL, expires INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS pairing (
                    code_hash TEXT PRIMARY KEY, user_hash TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
                    owner TEXT, expires INTEGER NOT NULL, last_poll INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS devices (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL,
                    created INTEGER NOT NULL, last_seen INTEGER, snapshot TEXT, revoked INTEGER NOT NULL DEFAULT 0);
                CREATE INDEX IF NOT EXISTS devices_owner ON devices(owner);
                CREATE INDEX IF NOT EXISTS devices_activity ON devices(COALESCE(last_seen, created));
                CREATE INDEX IF NOT EXISTS devices_revoked ON devices(revoked);
                CREATE TABLE IF NOT EXISTS limits (key TEXT PRIMARY KEY, bucket INTEGER NOT NULL, count INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS teams (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, owner TEXT NOT NULL, created INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS team_members (
                    id TEXT PRIMARY KEY, team_id TEXT NOT NULL, owner TEXT NOT NULL, joined INTEGER NOT NULL,
                    UNIQUE(team_id, owner));
                CREATE INDEX IF NOT EXISTS team_members_owner ON team_members(owner, team_id);
                CREATE TABLE IF NOT EXISTS team_invites (
                    id TEXT PRIMARY KEY, team_id TEXT NOT NULL, code_hash TEXT UNIQUE NOT NULL, expires INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS device_shares (
                    team_id TEXT NOT NULL, device_id TEXT NOT NULL, PRIMARY KEY(team_id, device_id));
                CREATE INDEX IF NOT EXISTS device_shares_device ON device_shares(device_id);
            """)
        self._ready = True

    def _purge_devices(self, db) -> int:
        cutoff = int(self.clock()) - DEVICE_RETENTION_SECONDS
        condition = "revoked = 1 OR COALESCE(last_seen, created) <= ?"
        db.execute("DELETE FROM device_shares WHERE device_id IN "
                   f"(SELECT id FROM devices WHERE {condition})", (cutoff,))
        return db.execute(f"DELETE FROM devices WHERE {condition}", (cutoff,)).rowcount

    def purge_inactive(self) -> int:
        """Remove expired device metadata and temporary authentication records."""
        with self.transaction(maintenance=False) as db:
            count = self._purge_devices(db)
            now = int(self.clock())
            for table in ("sessions", "pairing", "team_invites"):
                db.execute(f"DELETE FROM {table} WHERE expires <= ?", (now,))
            db.execute("DELETE FROM limits WHERE bucket < ?", (now // 60 - 2,))
            return count

    @contextmanager
    def transaction(self, *, maintenance: bool = True):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            db.execute("PRAGMA secure_delete = ON")
            if maintenance and self._ready:
                self._purge_devices(db)
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def allow(self, key: str, maximum: int, seconds: int = 60) -> bool:
        bucket = int(self.clock()) // seconds
        with self.transaction() as db:
            db.execute("DELETE FROM limits WHERE bucket < ?", (bucket - 2,))
            row = db.execute("SELECT bucket, count FROM limits WHERE key = ?", (key,)).fetchone()
            count = row["count"] + 1 if row and row["bucket"] == bucket else 1
            db.execute("INSERT OR REPLACE INTO limits VALUES (?, ?, ?)", (key, bucket, count))
            return count <= maximum

    def session(self, owner: str) -> str:
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        now = int(self.clock())
        with self.transaction() as db:
            db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
            db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (digest(token), owner, csrf, now + 43200))
        return token

    def read_session(self, token: str) -> dict | None:
        with self.transaction() as db:
            row = db.execute("SELECT owner, csrf FROM sessions WHERE token_hash = ? AND expires > ?",
                             (digest(token), int(self.clock()))).fetchone()
            return dict(row) if row else None

    def logout(self, token: str):
        with self.transaction() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (digest(token),))

    def start_pair(self, name: str) -> tuple[str, str]:
        code = secrets.token_urlsafe(32)
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        user_code = "".join(secrets.choice(alphabet) for _ in range(10))
        now = int(self.clock())
        with self.transaction() as db:
            db.execute("DELETE FROM pairing WHERE expires <= ?", (now,))
            db.execute("INSERT INTO pairing(code_hash, user_hash, name, expires) VALUES (?, ?, ?, ?)",
                       (digest(code), digest(user_code), name, now + 600))
        return code, user_code

    def pair_name(self, user_code: str) -> str | None:
        with self.transaction() as db:
            row = db.execute("SELECT name FROM pairing WHERE user_hash = ? AND expires > ? AND owner IS NULL",
                             (digest(user_code), int(self.clock()))).fetchone()
            return row["name"] if row else None

    def approve(self, user_code: str, owner: str) -> bool:
        with self.transaction() as db:
            return db.execute("UPDATE pairing SET owner = ? WHERE user_hash = ? AND expires > ? AND owner IS NULL",
                              (owner, digest(user_code), int(self.clock()))).rowcount == 1

    def claim(self, code: str) -> tuple[str, str | None]:
        now = int(self.clock())
        with self.transaction() as db:
            row = db.execute("SELECT * FROM pairing WHERE code_hash = ?", (digest(code),)).fetchone()
            if not row or row["expires"] <= now:
                return "expired", None
            if row["last_poll"] and now - row["last_poll"] < 5:
                return "slow_down", None
            db.execute("UPDATE pairing SET last_poll = ? WHERE code_hash = ?", (now, digest(code)))
            if not row["owner"]:
                return "pending", None
            token = secrets.token_urlsafe(32)
            db.execute("INSERT INTO devices(id, owner, name, token_hash, created) VALUES (?, ?, ?, ?, ?)",
                       (str(uuid.uuid4()), row["owner"], row["name"], digest(token), now))
            db.execute("DELETE FROM pairing WHERE code_hash = ?", (digest(code),))
            return "approved", token

    def snapshot(self, token: str, payload: dict) -> bool:
        with self.transaction() as db:
            return db.execute("UPDATE devices SET snapshot = ?, last_seen = ? WHERE token_hash = ? AND revoked = 0",
                              (json.dumps(payload, separators=(",", ":")), int(self.clock()), digest(token))).rowcount == 1

    def devices(self, owner: str) -> list[dict]:
        with self.transaction() as db:
            rows = db.execute("SELECT id, name, created, last_seen, snapshot FROM devices "
                              "WHERE owner = ? AND revoked = 0 ORDER BY created DESC", (owner,)).fetchall()
            return [{**dict(row), "snapshot": json.loads(row["snapshot"]) if row["snapshot"] else None} for row in rows]

    def revoke(self, owner: str, device_id: str) -> bool:
        with self.transaction() as db:
            changed = db.execute("DELETE FROM devices WHERE id = ? AND owner = ? AND revoked = 0",
                                 (device_id, owner)).rowcount == 1
            if changed:
                db.execute("DELETE FROM device_shares WHERE device_id = ?", (device_id,))
            return changed
