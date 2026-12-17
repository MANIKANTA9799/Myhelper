from dataclasses import dataclass
from fnmatch import fnmatchcase
import os
from pathlib import Path
import stat
from typing import Iterator

from pathspec import GitIgnoreSpec

from myhelper_companion.repository.content import read_ignore_text


@dataclass(frozen=True)
class ScanConfig:
    excluded_directories: frozenset[str] = frozenset({
        ".git", ".venv", "venv", "node_modules", "__pycache__",
        ".next", "dist", "build",
    })
    # Content readers must enforce this limit. Discovery returns metadata only.
    max_file_size_bytes: int = 2_000_000
    allow_sensitive_files: bool = False

    def __post_init__(self) -> None:
        if self.max_file_size_bytes < 0:
            raise ValueError("max_file_size_bytes must be nonnegative")


@dataclass(frozen=True)
class FileEntry:
    path: str  # POSIX path relative to the project root
    size_bytes: int
    suffix: str
    modified_time_ns: int


_SENSITIVE_DIRECTORIES = frozenset({".ssh", ".aws", ".azure", ".gnupg", ".kube"})
_SENSITIVE_FILES = (
    ".env", ".env.*", ".envrc", "*.pem", "*.key", "*.p12", "*.pfx",
    "*.jks", "*.keystore", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*",
    ".npmrc", ".pypirc", ".netrc", ".git-credentials", "credentials.json",
    "secrets.json", "service-account*.json",
)
_WINDOWS_DEVICES = frozenset(
    {"CON", "PRN", "AUX", "NUL"} | {prefix + digit for prefix in ("COM", "LPT") for digit in "123456789¹²³"}
)


class ScanError(RuntimeError):
    """A strict scan could not inspect a path safely."""


class RepositoryScanner:
    def __init__(self, root: Path, config: ScanConfig | None = None):
        self.root = Path(root).expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise NotADirectoryError(f"Not a directory: {self.root}")
        self.config = config if config is not None else ScanConfig()

    def _safe_path(self, path: Path, *, strict: bool) -> bool:
        """Reject links, junctions and paths resolving outside the root."""
        try:
            return not path.is_symlink() and path.resolve(strict=True) == path
        except (OSError, RuntimeError, ValueError) as error:
            if strict:
                raise ScanError(f"Cannot inspect {path}") from error
            return False

    @staticmethod
    def _ignored(path: Path, scopes: list[tuple[Path, GitIgnoreSpec]], *, directory: bool) -> bool:
        ignored = False
        for base, spec in scopes:
            relative = path.relative_to(base).as_posix()
            if directory:
                relative += "/"
            match = spec.check_file(relative).include
            if match is not None:
                ignored = match
        return ignored

    def allows_new_file(self, relative: str) -> bool:
        """Check a proposed new path against the current discovery policy."""
        parts = relative.split("/")
        if (not relative or len(relative) > 1024 or "\\" in relative or ":" in relative
                or any(p in ("", ".", "..") or p.endswith((" ", "."))
                       or p.split(".")[0].rstrip(" ").upper() in _WINDOWS_DEVICES
                       or any(ord(c) < 32 for c in p) for p in parts)):
            return False
        scopes: list[tuple[Path, GitIgnoreSpec]] = []
        current = self.root
        try:
            for position, part in enumerate(parts):
                if (part.casefold() == ".git" or part in self.config.excluded_directories
                        or (not self.config.allow_sensitive_files and (
                            part.casefold() in _SENSITIVE_DIRECTORIES or any(
                                fnmatchcase(part.casefold(), pattern) for pattern in _SENSITIVE_FILES)))):
                    return False
                ignore = current / ".gitignore"
                if current.is_dir() and os.path.lexists(ignore):
                    if not self._safe_path(ignore, strict=True) or not ignore.is_file():
                        return False
                    scopes.append((current, GitIgnoreSpec.from_lines(
                        read_ignore_text(self.root, ignore.relative_to(self.root).as_posix()).splitlines()
                    )))
                target = current / part
                is_directory = position < len(parts) - 1
                if self._ignored(target, scopes, directory=is_directory):
                    return False
                if os.path.lexists(target):
                    if not is_directory or not self._safe_path(target, strict=True) or not target.is_dir():
                        return False
                current = target
            return True
        except (OSError, ValueError, RuntimeError):
            return False

    def scan(self, *, strict: bool = False, ordered: bool = False) -> Iterator[FileEntry]:
        def handle_walk_error(error: OSError) -> None:
            if strict:
                raise ScanError(f"Cannot scan {error.filename}") from error

        # Keep only rules belonging to the current directory and its ancestors.
        scopes: list[tuple[Path, GitIgnoreSpec]] = []
        for current_root, dirs, files in os.walk(
            self.root, topdown=True, followlinks=False, onerror=handle_walk_error
        ):
            if ordered:
                dirs.sort()
                files.sort()
            current = Path(current_root)
            while scopes and not current.is_relative_to(scopes[-1][0]):
                scopes.pop()

            if ".gitignore" in files:
                ignore_file = current / ".gitignore"
                try:
                    if not self._safe_path(ignore_file, strict=strict) or not ignore_file.is_file():
                        raise OSError("Unsafe ignore file")
                    lines = read_ignore_text(
                        self.root, ignore_file.relative_to(self.root).as_posix()
                    ).splitlines()
                    scopes.append((current, GitIgnoreSpec.from_lines(lines)))
                except (OSError, UnicodeError, ValueError) as error:
                    if strict:
                        raise ScanError(f"Cannot read ignore rules in {current}") from error
                    # Avoid exposing files when their ignore rules cannot be read.
                    dirs[:] = []
                    continue

            allowed_dirs = []
            for name in dirs:
                path = current / name
                if name.casefold() == ".git" or name in self.config.excluded_directories:
                    continue
                if not self.config.allow_sensitive_files and name.casefold() in _SENSITIVE_DIRECTORIES:
                    continue
                if not self._safe_path(path, strict=strict) or self._ignored(path, scopes, directory=True):
                    continue
                allowed_dirs.append(name)
            dirs[:] = allowed_dirs

            for name in files:
                if name.casefold() == ".git":
                    continue
                if not self.config.allow_sensitive_files and any(
                    fnmatchcase(name.casefold(), pattern) for pattern in _SENSITIVE_FILES
                ):
                    continue
                path = current / name
                if self._ignored(path, scopes, directory=False) or not self._safe_path(path, strict=strict):
                    continue
                try:
                    metadata = path.stat()
                    if not stat.S_ISREG(metadata.st_mode):
                        continue
                except OSError as error:
                    if strict:
                        raise ScanError(f"Cannot inspect {path}") from error
                    continue
                yield FileEntry(
                    path=path.relative_to(self.root).as_posix(),
                    size_bytes=metadata.st_size,
                    suffix=path.suffix,
                    modified_time_ns=metadata.st_mtime_ns,
                )
