import json
import secrets
import uuid

from myhelper_cloud.store import CloudStore, digest


class TeamError(Exception):
    status = 404


class TeamConflict(TeamError):
    status = 409


class TeamStore:
    """Membership and device-owner consent are checked within each transaction."""

    def __init__(self, store: CloudStore):
        self.store = store

    @staticmethod
    def _member(db, team_id, owner):
        row = db.execute("SELECT t.*, m.id AS member_id FROM teams t JOIN team_members m ON m.team_id = t.id "
                         "WHERE t.id = ? AND m.owner = ?", (team_id, owner)).fetchone()
        if not row:
            raise TeamError("Team not found")
        return row

    @classmethod
    def _owner(cls, db, team_id, owner):
        row = cls._member(db, team_id, owner)
        if row["owner"] != owner:
            raise TeamError("Team not found")
        return row

    def create(self, owner: str, name: str) -> str:
        name = name.strip()
        if not 1 <= len(name) <= 80 or any(ord(c) < 32 for c in name):
            raise TeamConflict("Invalid team name")
        team_id, now = str(uuid.uuid4()), int(self.store.clock())
        with self.store.transaction() as db:
            if db.execute("SELECT COUNT(*) FROM teams WHERE owner = ?", (owner,)).fetchone()[0] >= 20:
                raise TeamConflict("Team limit reached")
            db.execute("INSERT INTO teams VALUES (?, ?, ?, ?)", (team_id, name, owner, now))
            db.execute("INSERT INTO team_members VALUES (?, ?, ?, ?)", (str(uuid.uuid4()), team_id, owner, now))
        return team_id

    def list(self, owner: str) -> list[dict]:
        with self.store.transaction() as db:
            rows = db.execute("SELECT t.id, t.name, t.owner FROM teams t JOIN team_members m ON m.team_id = t.id "
                              "WHERE m.owner = ? ORDER BY t.name, t.id", (owner,)).fetchall()
            return [{"id": r["id"], "name": r["name"], "is_owner": r["owner"] == owner} for r in rows]

    def invite(self, team_id: str, owner: str) -> str:
        code, now = secrets.token_urlsafe(32), int(self.store.clock())
        with self.store.transaction() as db:
            self._owner(db, team_id, owner)
            db.execute("DELETE FROM team_invites WHERE expires <= ?", (now,))
            if db.execute("SELECT COUNT(*) FROM team_invites WHERE team_id = ?", (team_id,)).fetchone()[0] >= 20:
                raise TeamConflict("Invitation limit reached")
            db.execute("INSERT INTO team_invites VALUES (?, ?, ?, ?)", (str(uuid.uuid4()), team_id, digest(code), now + 86400))
        return code

    def inspect_invite(self, code: str) -> str:
        with self.store.transaction() as db:
            row = db.execute("SELECT t.name FROM team_invites i JOIN teams t ON t.id = i.team_id "
                             "WHERE i.code_hash = ? AND i.expires > ?", (digest(code), int(self.store.clock()))).fetchone()
            if not row:
                raise TeamError("Invitation unavailable")
            return row["name"]

    def join(self, code: str, owner: str) -> str:
        now = int(self.store.clock())
        with self.store.transaction() as db:
            row = db.execute("SELECT i.id, i.team_id FROM team_invites i JOIN teams t ON t.id = i.team_id "
                             "WHERE i.code_hash = ? AND i.expires > ?", (digest(code), now)).fetchone()
            if not row:
                raise TeamError("Invitation unavailable")
            team_id = row["team_id"]
            if db.execute("SELECT 1 FROM team_members WHERE team_id = ? AND owner = ?", (team_id, owner)).fetchone():
                raise TeamConflict("Already a member")
            if db.execute("SELECT COUNT(*) FROM team_members WHERE team_id = ?", (team_id,)).fetchone()[0] >= 100:
                raise TeamConflict("Team is full")
            db.execute("INSERT INTO team_members VALUES (?, ?, ?, ?)", (str(uuid.uuid4()), team_id, owner, now))
            db.execute("DELETE FROM team_invites WHERE id = ?", (row["id"],))
            return team_id

    def detail(self, team_id: str, owner: str) -> dict:
        with self.store.transaction() as db:
            team = self._member(db, team_id, owner)
            is_owner = team["owner"] == owner
            members = db.execute("SELECT id, owner FROM team_members WHERE team_id = ? ORDER BY joined, id", (team_id,)).fetchall()
            invites = db.execute("SELECT id, expires FROM team_invites WHERE team_id = ? AND expires > ? ORDER BY expires",
                                 (team_id, int(self.store.clock()))).fetchall() if is_owner else []
            devices = db.execute("SELECT d.name, d.last_seen, d.snapshot FROM device_shares s "
                                 "JOIN devices d ON d.id = s.device_id AND d.revoked = 0 "
                                 "JOIN team_members m ON m.team_id = s.team_id AND m.owner = d.owner "
                                 "WHERE s.team_id = ? ORDER BY d.name, d.id", (team_id,)).fetchall()
            return {"id": team_id, "name": team["name"], "is_owner": is_owner, "member_id": team["member_id"],
                    "members": [{"id": m["id"], "is_owner": m["owner"] == team["owner"]} for m in members] if is_owner else [],
                    "member_count": len(members), "invites": [dict(i) for i in invites],
                    "devices": [{"name": d["name"], "last_seen": d["last_seen"],
                                 "snapshot": json.loads(d["snapshot"]) if d["snapshot"] else None} for d in devices]}

    def cancel_invite(self, team_id: str, owner: str, invite_id: str) -> bool:
        with self.store.transaction() as db:
            self._owner(db, team_id, owner)
            return db.execute("DELETE FROM team_invites WHERE team_id = ? AND id = ?", (team_id, invite_id)).rowcount == 1

    @staticmethod
    def _remove_member(db, team_id, member):
        db.execute("DELETE FROM device_shares WHERE team_id = ? AND device_id IN (SELECT id FROM devices WHERE owner = ?)",
                   (team_id, member["owner"]))
        db.execute("DELETE FROM team_members WHERE team_id = ? AND id = ?", (team_id, member["id"]))

    def remove(self, team_id: str, owner: str, member_id: str) -> bool:
        with self.store.transaction() as db:
            self._owner(db, team_id, owner)
            member = db.execute("SELECT id, owner FROM team_members WHERE team_id = ? AND id = ?", (team_id, member_id)).fetchone()
            if not member or member["owner"] == owner:
                return False
            self._remove_member(db, team_id, member)
            return True

    def leave(self, team_id: str, owner: str) -> bool:
        with self.store.transaction() as db:
            team = self._member(db, team_id, owner)
            if team["owner"] == owner:
                raise TeamConflict("The owner must delete the team to leave")
            self._remove_member(db, team_id, {"id": team["member_id"], "owner": owner})
            return True

    def delete(self, team_id: str, owner: str, confirmation: str):
        with self.store.transaction() as db:
            team = self._owner(db, team_id, owner)
            if confirmation != team["name"]:
                raise TeamConflict("Enter the exact team name to delete it")
            for table in ("device_shares", "team_invites", "team_members"):
                db.execute(f"DELETE FROM {table} WHERE team_id = ?", (team_id,))
            db.execute("DELETE FROM teams WHERE id = ?", (team_id,))

    def share(self, team_id: str, owner: str, device_id: str, enabled: bool):
        with self.store.transaction() as db:
            self._member(db, team_id, owner)
            if not db.execute("SELECT 1 FROM devices WHERE id = ? AND owner = ? AND revoked = 0", (device_id, owner)).fetchone():
                raise TeamError("Device not found")
            if enabled:
                db.execute("INSERT OR IGNORE INTO device_shares VALUES (?, ?)", (team_id, device_id))
            else:
                db.execute("DELETE FROM device_shares WHERE team_id = ? AND device_id = ?", (team_id, device_id))

    def shared(self, owner: str) -> set[tuple[str, str]]:
        with self.store.transaction() as db:
            rows = db.execute("SELECT s.team_id, s.device_id FROM device_shares s JOIN devices d ON d.id = s.device_id "
                              "JOIN team_members m ON m.team_id = s.team_id AND m.owner = d.owner "
                              "WHERE d.owner = ? AND d.revoked = 0", (owner,)).fetchall()
            return {(r["team_id"], r["device_id"]) for r in rows}
