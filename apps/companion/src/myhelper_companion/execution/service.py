import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import time
import uuid

from myhelper_companion.execution.process import ProcessResult, run_bounded
from myhelper_companion.repository.content import _open_project_file
from myhelper_companion.repository.context import ContextSnippet
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.repository.scanner import RepositoryScanner
from myhelper_companion.orchestration.specialist_outputs import _validate_patch
from myhelper_companion.storage.database import default_data_directory


class ExecutionConflict(RuntimeError):
    pass


class ExecutionNotFound(KeyError):
    pass


class ExecutionError(RuntimeError):
    pass


TEST_TEMPLATES = {
    "pytest": (sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"),
    "unittest": (sys.executable, "-m", "unittest", "discover"),
}


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _encode(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _safe_relative(path: str) -> bool:
    return bool(path and len(path) <= 1024 and "\\" not in path and ":" not in path
                and all(p not in ("", ".", "..") and p.casefold() != ".git"
                        and not p.endswith((" ", ".")) and not any(ord(c) < 32 for c in p)
                        for p in path.split("/")))


def _fingerprint(root: Path, relative: str) -> str | None:
    if not _safe_relative(relative):
        raise ExecutionConflict("Unsafe patch path")
    path = root.joinpath(*relative.split("/"))
    try:
        if path.resolve() != path or root.resolve(strict=True) != root:
            raise ExecutionConflict("A patch path resolves through a link")
        if not os.path.lexists(path):
            return None
        fd = _open_project_file(root, relative)
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_size > 10_000_000:
                raise ExecutionConflict("Unsupported patch target")
            digest = hashlib.sha256()
            with os.fdopen(fd, "rb", closefd=False) as stream:
                for chunk in iter(lambda: stream.read(65536), b""):
                    digest.update(chunk)
            after = os.fstat(fd)
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ExecutionConflict("A patch target changed while being read")
            executable = int(bool(before.st_mode & 0o111)) if os.name != "nt" else 0
            return digest.hexdigest() + ":" + str(executable)
        finally:
            os.close(fd)
    except (OSError, RuntimeError) as exc:
        if isinstance(exc, ExecutionConflict):
            raise
        raise ExecutionConflict("A patch target cannot be inspected safely") from exc


def _snapshot(root: Path, paths) -> dict:
    return {path: _fingerprint(root, path) for path in paths}


class ExecutionService:
    """Owns isolated worktrees and applies only approved, recorded patches."""

    def __init__(self, index: RepositoryIndexer, *, workspace_root: Path | None = None):
        self.index = index
        self.database = index.database
        self.root = (workspace_root or default_data_directory() / "worktrees").expanduser().resolve()
        self.git = shutil.which("git")

    def _git(self, cwd: Path, args: list[str], *, text: str | None = None,
             allowed: tuple[int, ...] = (0,)) -> ProcessResult:
        if not self.git:
            raise ExecutionError("Git is unavailable")
        hooks = self.root / ".empty-hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        if any(hooks.iterdir()):
            raise ExecutionConflict("The disabled-hooks directory must be empty")
        argv = [str(Path(self.git).resolve()), "-c", "core.hooksPath=" + str(hooks),
                "-c", "core.fsmonitor=false", "-c", "core.longpaths=true", "-c", "submodule.recurse=false",
                "-c", "core.attributesFile=" + os.devnull, "--literal-pathspecs", *args]
        try:
            result = run_bounded(argv, cwd, timeout=60, output_limit=256_000, git=True, input_text=text)
        except OSError as exc:
            raise ExecutionError("Git could not be started") from exc
        if result.timed_out or result.truncated or result.exit_code not in allowed:
            raise ExecutionConflict("Git operation failed or exceeded its limits")
        return result

    def _repo(self, project_id: int) -> Path:
        project = self.index.get_registered(project_id)
        if project is None:
            raise ExecutionNotFound("Project not found")
        root = Path(project.root)
        try:
            if root.resolve(strict=True) != root or not root.is_dir():
                raise ExecutionConflict("Registered project root changed")
        except OSError as exc:
            raise ExecutionConflict("Project root is unavailable") from exc
        if self.root == root or self.root.is_relative_to(root):
            raise ExecutionConflict("Worktree storage must be outside the project")
        top = self._git(root, ["rev-parse", "--show-toplevel"]).output.strip()
        if os.path.normcase(str(Path(top).resolve())) != os.path.normcase(str(root)):
            raise ExecutionConflict("Project must be the Git worktree root")
        filters = self._git(root, ["config", "--includes", "--get-regexp", r"^filter\."], allowed=(0, 1))
        if filters.exit_code == 0:
            raise ExecutionConflict("Repositories with configured Git filters require manual execution")
        return root

    def _owned_path(self, workspace_id: str, stored: str | None = None) -> Path:
        try:
            if str(uuid.UUID(workspace_id)) != workspace_id:
                raise ValueError
        except ValueError as exc:
            raise ExecutionNotFound("Workspace not found") from exc
        path = self.root / uuid.UUID(workspace_id).hex[:16]
        if path.resolve() != path or (stored is not None and Path(stored) != path):
            raise ExecutionConflict("Workspace path changed")
        return path

    @staticmethod
    def _event(connection, workspace_id, event, detail=None):
        connection.execute(
            "INSERT INTO execution_events(workspace_id, event, detail_json, created_at_ns) VALUES (?, ?, ?, ?)",
            (workspace_id, event, _encode(detail or {}), time.time_ns()),
        )

    @staticmethod
    def _row(connection, project_id, workspace_id):
        row = connection.execute(
            "SELECT * FROM execution_workspaces WHERE project_id = ? AND id = ?", (project_id, workspace_id),
        ).fetchone()
        if row is None:
            raise ExecutionNotFound("Workspace not found")
        return row

    def get(self, project_id: int, workspace_id: str) -> dict:
        with self.database.connect() as connection:
            row = self._row(connection, project_id, workspace_id)
            tests = connection.execute(
                "SELECT * FROM execution_tests WHERE workspace_id = ? ORDER BY id", (workspace_id,),
            ).fetchall()
            events = connection.execute(
                "SELECT event, detail_json, created_at_ns FROM execution_events WHERE workspace_id = ? ORDER BY id",
                (workspace_id,),
            ).fetchall()
        return {"id": row["id"], "project_id": project_id, "run_id": row["run_id"],
                "path": row["path"], "base_commit": row["base_commit"], "patch_sha256": row["patch_sha256"],
                "status": row["status"], "operation": row["operation"], "removed": bool(row["removed"]),
                "before": json.loads(row["before_json"]), "after": json.loads(row["after_json"]),
                "tests": [{**dict(t), "truncated": bool(t["truncated"]), "timed_out": bool(t["timed_out"]),
                           "created_at_ns": str(t["created_at_ns"])} for t in tests],
                "events": [{"event": e["event"], "detail": json.loads(e["detail_json"]),
                            "created_at_ns": str(e["created_at_ns"])} for e in events]}

    def list_workspaces(self, project_id: int) -> list[dict]:
        if self.index.get_registered(project_id) is None:
            raise ExecutionNotFound("Project not found")
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT id, run_id, status, operation, removed FROM execution_workspaces "
                "WHERE project_id = ? ORDER BY created_at_ns DESC LIMIT 200", (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def _begin(self, project_id: int, workspace_id: str, operation: str, statuses: tuple[str, ...],
               *, require_present: bool = True):
        with self.database.transaction() as connection:
            row = self._row(connection, project_id, workspace_id)
            if row["operation"] or row["status"] not in statuses or (require_present and row["removed"]):
                raise ExecutionConflict("Workspace is busy or in an incompatible state")
            if operation in ("integrate", "rollback") and connection.execute(
                "SELECT 1 FROM execution_workspaces WHERE project_id = ? AND id != ? "
                "AND operation IN ('integrate', 'rollback') LIMIT 1", (project_id, workspace_id),
            ).fetchone():
                raise ExecutionConflict("Another working-tree operation is in progress")
            connection.execute("UPDATE execution_workspaces SET operation = ?, updated_at_ns = ? WHERE id = ?",
                               (operation, time.time_ns(), workspace_id))
            self._event(connection, workspace_id, operation + "_started")
            return row

    def _end(self, workspace_id: str, operation: str, *, status: str | None = None, removed: bool = False,
             detail=None):
        with self.database.transaction() as connection:
            row = connection.execute("SELECT status, removed, operation FROM execution_workspaces WHERE id = ?",
                                     (workspace_id,)).fetchone()
            if row is None or row["operation"] != operation:
                raise ExecutionConflict("Workspace operation changed")
            connection.execute(
                "UPDATE execution_workspaces SET status = ?, operation = NULL, removed = ?, updated_at_ns = ? WHERE id = ?",
                (status or row["status"], int(removed or row["removed"]), time.time_ns(), workspace_id),
            )
            self._event(connection, workspace_id, operation + "_finished", detail)

    def _approved_patch(self, project_id: int, run_id: int) -> str:
        with self.database.connect() as connection:
            run = connection.execute(
                "SELECT status, workflow FROM task_runs WHERE id = ? AND project_id = ?", (run_id, project_id),
            ).fetchone()
            if run is None:
                raise ExecutionNotFound("Run not found")
            if run["status"] != "succeeded" or run["workflow"] != "engineering":
                raise ExecutionConflict("A completed engineering run is required")
            rows = connection.execute("""
                SELECT r.artifact_json FROM agent_reviews r JOIN tasks t ON t.id = r.task_id
                WHERE t.run_id = ? AND t.attempt = r.attempt AND t.status = 'succeeded'
                  AND r.status = 'approved' AND t.agent IN ('coding', 'testing') ORDER BY t.position
            """, (run_id,)).fetchall()
        patches = [json.loads(row[0]).get("patch") for row in rows]
        patches = [patch for patch in patches if patch]
        if not patches:
            raise ExecutionConflict("No approved patches are available")
        # Multiple specialists may approve the same proposal. Apply it only once.
        normalized = dict.fromkeys(patch.rstrip("\r\n") + "\n" for patch in patches)
        return "".join(normalized)

    def _patch_paths(self, root: Path, patch: str) -> list[str]:
        result = self._git(root, ["apply", "--numstat", "-z", "--whitespace=nowarn", "-"], text=patch)
        paths = []
        for record in result.output.split("\0"):
            if not record:
                continue
            parts = record.split("\t", 2)
            if len(parts) != 3 or not parts[0].isdigit() or not parts[1].isdigit():
                raise ExecutionConflict("Unsupported patch format")
            path = parts[2]
            if not _safe_relative(path) or path in paths or "\ufffd" in path:
                raise ExecutionConflict("Patch paths overlap or are unsafe")
            paths.append(path)
        if not paths or len(paths) > 100:
            raise ExecutionConflict("Patch has no paths or too many paths")
        return paths

    def _verify_patch_at_locations(self, root: Path, paths: list[str], patch: str) -> None:
        snippets = []
        total = 0
        for relative in paths:
            if _fingerprint(root, relative) is None:
                continue
            fd = _open_project_file(root, relative)
            try:
                before = os.fstat(fd)
                total += before.st_size
                if before.st_size > 2_000_000 or total > 20_000_000:
                    raise ExecutionConflict("Patch source exceeds the verification limit")
                with os.fdopen(fd, "rb", closefd=False) as stream:
                    data = stream.read(2_000_001)
                after = os.fstat(fd)
                if len(data) != before.st_size or (before.st_size, before.st_mtime_ns) != (
                    after.st_size, after.st_mtime_ns
                ):
                    raise ExecutionConflict("Patch source changed during verification")
                lines = data.decode("utf-8-sig").splitlines()
                snippets.append(ContextSnippet(relative, 1, len(lines), "\n".join(lines), 0, False))
            except UnicodeError as exc:
                raise ExecutionConflict("Patch source is not UTF-8") from exc
            finally:
                os.close(fd)
        scanner = RepositoryScanner(root, self.index.config)
        try:
            _validate_patch(patch, tuple(snippets), scanner.allows_new_file)
        except ValueError as exc:
            raise ExecutionConflict("Approved patch does not match the worktree at its recorded locations") from exc

    def create(self, project_id: int, run_id: int, *, approve: bool) -> dict:
        if not approve:
            raise ExecutionConflict("Workspace creation requires approval")
        patch = self._approved_patch(project_id, run_id)
        root = self._repo(project_id)
        commit = self._git(root, ["rev-parse", "--verify", "HEAD"]).output.strip()
        if not commit or any(c not in "0123456789abcdef" for c in commit):
            raise ExecutionConflict("A valid Git HEAD is required")
        paths = self._patch_paths(root, patch)
        workspace_id = str(uuid.uuid4())
        path = self._owned_path(workspace_id)
        if os.path.lexists(path):
            raise ExecutionConflict("Workspace path already exists")
        now = time.time_ns()
        with self.database.transaction() as connection:
            connection.execute("""
                INSERT INTO execution_workspaces(id, project_id, run_id, path, base_commit, patch,
                    patch_sha256, status, operation, created_at_ns, updated_at_ns)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'creating', 'create', ?, ?)
            """, (workspace_id, project_id, run_id, str(path), commit, patch, _digest(patch), now, now))
            self._event(connection, workspace_id, "create_started")
        try:
            self._git(root, ["worktree", "add", "--detach", "--", str(path), commit])
            self._owned_path(workspace_id, str(path))
            before = _snapshot(path, paths)
            self._verify_patch_at_locations(path, paths, patch)
            self._git(path, ["apply", "--check", "--whitespace=nowarn", "-"], text=patch)
            self._git(path, ["apply", "--whitespace=nowarn", "-"], text=patch)
            after = _snapshot(path, paths)
            if before == after:
                raise ExecutionConflict("Patch did not change the isolated workspace")
            with self.database.transaction() as connection:
                connection.execute("UPDATE execution_workspaces SET before_json = ?, after_json = ? WHERE id = ?",
                                   (_encode(before), _encode(after), workspace_id))
            self._end(workspace_id, "create", status="ready")
        except Exception:
            self._end(workspace_id, "create", status="failed", detail={"workspace_id": workspace_id})
            raise
        return self.get(project_id, workspace_id)

    @staticmethod
    def _approval(row, action: str) -> str:
        return _digest(_encode([row["id"], action, row["patch_sha256"], row["before_json"], row["after_json"]]))

    def preview(self, project_id: int, workspace_id: str) -> dict:
        root = self._repo(project_id)
        with self.database.connect() as connection:
            row = self._row(connection, project_id, workspace_id)
        if row["operation"] or row["status"] not in ("ready", "integrated", "rolled_back"):
            raise ExecutionConflict("Workspace is busy or cannot be integrated")
        action = "rollback" if row["status"] == "integrated" else "integrate"
        expected = json.loads(row["after_json"] if action == "rollback" else row["before_json"])
        actual = _snapshot(root, expected)
        staged = self._staged_paths(root, list(expected))
        conflicts = [path for path in expected if actual[path] != expected[path] or path in staged]
        return {"action": action, "patch": row["patch"], "patch_sha256": row["patch_sha256"],
                "approval_hash": self._approval(row, action), "conflicts": conflicts}

    def _staged_paths(self, root: Path, paths: list[str]) -> set[str]:
        result = self._git(root, ["diff", "--cached", "--name-only", "-z", "--no-ext-diff",
                                  "--no-textconv", "HEAD", "--", *paths])
        staged = set(filter(None, result.output.split("\0")))
        if not staged.issubset(paths):
            raise ExecutionConflict("Git returned an unexpected staged path")
        return staged

    def _registered_worktree(self, root: Path, path: Path) -> bool:
        listing = self._git(root, ["worktree", "list", "--porcelain", "-z"]).output
        return any(Path(item[9:]).resolve() == path for item in listing.split("\0") if item.startswith("worktree "))

    def _verify_worktree(self, root: Path, path: Path) -> None:
        if not path.is_dir() or not self._registered_worktree(root, path):
            raise ExecutionConflict("Workspace is unavailable")
        top = self._git(path, ["rev-parse", "--show-toplevel"]).output.strip()
        common = ["rev-parse", "--path-format=absolute", "--git-common-dir"]
        root_common = self._git(root, common).output.strip()
        path_common = self._git(path, common).output.strip()
        if Path(top).resolve() != path or Path(root_common).resolve() != Path(path_common).resolve():
            raise ExecutionConflict("Workspace Git metadata changed")

    def changes(self, project_id: int, workspace_id: str) -> dict:
        root = self._repo(project_id)
        with self.database.connect() as connection:
            row = self._row(connection, project_id, workspace_id)
        path = self._owned_path(workspace_id, row["path"])
        if row["removed"]:
            raise ExecutionConflict("Workspace is unavailable")
        self._verify_worktree(root, path)
        expected = json.loads(row["after_json"])
        result = self._git(path, ["status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all"])
        changes = []
        for record in filter(None, result.output.split("\0")):
            if len(record) < 4 or record[2] != " " or not _safe_relative(record[3:]):
                raise ExecutionConflict("Git returned an unexpected workspace path")
            relative = record[3:]
            changes.append({"path": relative, "status": record[:2], "approved": relative in expected,
                            "matches_approved": relative in expected and _fingerprint(path, relative) == expected[relative]})
        for relative in expected:
            if not any(change["path"] == relative for change in changes):
                changes.append({"path": relative, "status": "unchanged", "approved": True,
                                "matches_approved": _fingerprint(path, relative) == expected[relative]})
        return {"changes": changes, "matches_approved": all(c["matches_approved"] for c in changes)}

    def integrate(self, project_id: int, workspace_id: str, *, approve: bool, approval_hash: str) -> dict:
        return self._apply_to_project(project_id, workspace_id, "integrate", approve, approval_hash)

    def rollback(self, project_id: int, workspace_id: str, *, approve: bool, approval_hash: str) -> dict:
        return self._apply_to_project(project_id, workspace_id, "rollback", approve, approval_hash)

    def _apply_to_project(self, project_id: int, workspace_id: str, action: str,
                          approve: bool, approval_hash: str) -> dict:
        if not approve:
            raise ExecutionConflict("Explicit approval is required")
        root = self._repo(project_id)
        statuses = ("ready", "rolled_back") if action == "integrate" else ("integrated",)
        row = self._begin(project_id, workspace_id, action, statuses, require_present=False)
        before, after = json.loads(row["before_json"]), json.loads(row["after_json"])
        expected, target = (before, after) if action == "integrate" else (after, before)
        applying = False
        try:
            if approval_hash != self._approval(row, action) or _digest(row["patch"]) != row["patch_sha256"]:
                raise ExecutionConflict("Approval does not match the recorded patch")
            if _snapshot(root, expected) != expected:
                raise ExecutionConflict("Working tree conflicts with the recorded patch")
            if self._staged_paths(root, list(expected)):
                raise ExecutionConflict("Patch targets have staged changes")
            args = ["apply", "--whitespace=nowarn"] + (["--reverse"] if action == "rollback" else [])
            self._git(root, [*args, "--check", "-"], text=row["patch"])
            # Once apply starts, preserve the operation marker on an ambiguous failure.
            applying = True
            self._git(root, [*args, "-"], text=row["patch"])
            if _snapshot(root, target) != target:
                raise ExecutionConflict("Applied changes differ from the recorded result; recovery required")
        except Exception:
            if not applying or _snapshot(root, expected) == expected:
                self._end(workspace_id, action, detail={"applied": False})
            raise
        self._end(workspace_id, action, status="integrated" if action == "integrate" else "rolled_back")
        return self.get(project_id, workspace_id)

    def test(self, project_id: int, workspace_id: str, *, template: str, approve: bool) -> dict:
        if not approve or template not in TEST_TEMPLATES:
            raise ExecutionConflict("An approved test template is required")
        self._repo(project_id)
        row = self._begin(project_id, workspace_id, "test", ("ready", "integrated", "rolled_back"))
        try:
            path = self._owned_path(workspace_id, row["path"])
            if not self.changes(project_id, workspace_id)["matches_approved"]:
                raise ExecutionConflict("Workspace differs from the approved patch; inspect its changes")
            result = run_bounded(list(TEST_TEMPLATES[template]), path, timeout=120, output_limit=64_000)
            with self.database.transaction() as connection:
                connection.execute(
                    "INSERT INTO execution_tests(workspace_id, template, exit_code, output, truncated, timed_out, created_at_ns) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (workspace_id, template, result.exit_code, result.output, int(result.truncated),
                     int(result.timed_out), time.time_ns()),
                )
        finally:
            self._end(workspace_id, "test")
        return self.get(project_id, workspace_id)

    def cleanup(self, project_id: int, workspace_id: str, *, approve_discard: bool) -> dict:
        if not approve_discard:
            raise ExecutionConflict("Discarding the isolated workspace requires approval")
        root = self._repo(project_id)
        row = self._begin(project_id, workspace_id, "cleanup", ("ready", "integrated", "rolled_back", "failed"))
        path = self._owned_path(workspace_id, row["path"])
        if path.exists() or self._registered_worktree(root, path):
            self._git(root, ["worktree", "remove", "--force", "--", str(path)])
        self._end(workspace_id, "cleanup", removed=True)
        return self.get(project_id, workspace_id)

    def recover(self, project_id: int, workspace_id: str, *, confirm_stopped: bool) -> dict:
        if not confirm_stopped:
            raise ExecutionConflict("Confirm the previous operation has stopped")
        root = self._repo(project_id)
        with self.database.connect() as connection:
            row = self._row(connection, project_id, workspace_id)
        operation = row["operation"]
        if operation in ("integrate", "rollback"):
            before, after = json.loads(row["before_json"]), json.loads(row["after_json"])
            actual = _snapshot(root, before)
            if actual == before:
                status = "ready" if operation == "integrate" else "rolled_back"
            elif actual == after:
                status = "integrated"
            else:
                raise ExecutionConflict("Working tree has partial or conflicting changes; inspect manually")
            self._end(workspace_id, operation, status=status, detail={"recovered": True})
        elif operation == "create":
            self._end(workspace_id, operation, status="failed", detail={"recovered": True})
        elif operation == "test":
            self._end(workspace_id, operation, detail={"recovered": True})
        elif operation == "cleanup":
            path = self._owned_path(workspace_id, row["path"])
            if path.exists():
                self._end(workspace_id, operation, detail={"recovered": True})
            else:
                if self._registered_worktree(root, path):
                    raise ExecutionConflict("Git still registers the missing worktree; inspect manually")
                self._end(workspace_id, operation, removed=True, detail={"recovered": True})
        else:
            raise ExecutionConflict("No recoverable operation is recorded")
        return self.get(project_id, workspace_id)
