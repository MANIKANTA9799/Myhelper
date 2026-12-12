from dataclasses import dataclass
from pathlib import Path
from typing import Iterator
import os
import stat

@dataclass(frozen=True)
class ScanConfig:
    excluded_directories: frozenset[str] = frozenset({
        ".git", ".venv", "venv", "node_modules", "__pycache__",
        ".next", "dist", "build"
    })
    max_file_size_bytes: int = 2_000_000


@dataclass(frozen=True)
class FileEntry:
    path: str                 # POSIX path relative to project root
    size_bytes: int
    suffix: str
    modified_time_ns: int


class RepositoryScanner:
   def __init__(self, root: Path, config: ScanConfig | None = None):
        self.root = Path(root).expanduser().resolve(strict=True)

        if not self.root.is_dir():
            raise NotADirectoryError(f"Not a directory: {self.root}")

        self.config = config if config is not None else ScanConfig()

   def scan(self) -> Iterator[FileEntry]:

        def ignore_walk_error(error: OSError) -> None:
            pass


        for current_root, dirs, files in os.walk(
            self.root,
            topdown=True,
            followlinks=False,
            onerror=ignore_walk_error
        ):

            # Skip excluded directories and directory symlinks
            dirs[:] = [
                d for d in dirs
                if d not in self.config.excluded_directories
                and not (Path(current_root) / d).is_symlink()
            ]

            for filename in files:
                file_path = Path(current_root) / filename

                try:
                    resolved_path = file_path.resolve(strict=True)

                    # Prevent symlinks from escaping the repository
                    resolved_path.relative_to(self.root)

                    metadata = resolved_path.stat()

                    # Only include regular files
                    if not stat.S_ISREG(metadata.st_mode):
                        continue

                except (OSError, ValueError):
                    continue

                yield FileEntry(
                    path=file_path.relative_to(self.root).as_posix(),
                    size_bytes=metadata.st_size,
                    suffix=file_path.suffix,
                    modified_time_ns=metadata.st_mtime_ns
                )
