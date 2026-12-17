from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re
from typing import Iterator, Literal

from myhelper_companion.repository.content import read_project_text
from myhelper_companion.repository.indexer import ProjectRootChangedError, RepositoryIndexer, _root_key
from myhelper_companion.repository.scanner import FileEntry, RepositoryScanner

SearchMode = Literal["filename", "content", "both"]


class ProjectNotIndexedError(KeyError):
    """The project must be indexed before searching."""


@dataclass(frozen=True)
class SearchHit:
    path: str
    kind: Literal["filename", "content"]
    line_number: int | None
    excerpt: str | None
    stale: bool


@dataclass(frozen=True)
class SearchResult:
    hits: tuple[SearchHit, ...]
    truncated: bool
    skipped_files: int


@dataclass(frozen=True)
class IndexedFile:
    entry: FileEntry
    stale: bool


def _excerpt(line: str, start: int, end: int, limit: int) -> str:
    line = line.rstrip("\r\n")
    padding = max(0, (limit - (end - start)) // 2)
    left = max(0, min(start - padding, len(line) - limit))
    return line[left:left + limit]


class RepositorySearcher:
    def __init__(self, index: RepositoryIndexer):
        self.index = index

    @contextmanager
    def indexed_files(
        self, root: Path, *, expected_root: Path | None = None
    ) -> Iterator[tuple[Path, Iterator[IndexedFile]]]:
        """Yield live, policy checked files belonging to one index snapshot."""
        scanner = RepositoryScanner(root, self.index.config)
        if expected_root is not None and os.path.normcase(str(scanner.root)) != os.path.normcase(str(expected_root)):
            raise ProjectRootChangedError("Registered project root has changed")
        with self.index.database.connect() as connection:
            connection.execute("BEGIN")
            try:
                project = connection.execute(
                    "SELECT id FROM projects WHERE root = ? AND indexed_at_ns IS NOT NULL",
                    (_root_key(scanner.root),),
                ).fetchone()
                if project is None:
                    raise ProjectNotIndexedError(str(scanner.root))

                def entries() -> Iterator[IndexedFile]:
                    for entry in scanner.scan(strict=True, ordered=True):
                        saved = connection.execute("""
                            SELECT size_bytes, modified_time_ns FROM files
                            WHERE project_id = ? AND path = ?
                        """, (project["id"], entry.path)).fetchone()
                        if saved is not None:
                            stale = (saved["size_bytes"] != entry.size_bytes
                                     or saved["modified_time_ns"] != entry.modified_time_ns)
                            yield IndexedFile(entry, stale)

                yield scanner.root, entries()
            finally:
                connection.rollback()

    def search(
        self, root: Path, query: str, *, mode: SearchMode = "both",
        case_sensitive: bool = False, limit: int = 50, excerpt_chars: int = 240,
        expected_root: Path | None = None,
    ) -> SearchResult:
        if not query or len(query) > 512 or "\n" in query or "\r" in query:
            raise ValueError("query must contain 1 to 512 characters on one line")
        if mode not in ("filename", "content", "both"):
            raise ValueError("invalid search mode")
        if not 1 <= limit <= 1000 or not 1 <= excerpt_chars <= 2000:
            raise ValueError("limit or excerpt_chars is out of range")

        pattern = re.compile(re.escape(query), 0 if case_sensitive else re.IGNORECASE)
        hits: list[SearchHit] = []
        skipped = 0
        with self.indexed_files(root, expected_root=expected_root) as (project_root, files):
            for indexed in files:
                entry, stale = indexed.entry, indexed.stale
                if mode in ("filename", "both") and pattern.search(entry.path):
                    if len(hits) == limit:
                        return SearchResult(tuple(hits), True, skipped)
                    hits.append(SearchHit(entry.path, "filename", None, None, stale))

                if mode in ("content", "both"):
                    content = read_project_text(project_root, entry, self.index.config.max_file_size_bytes)
                    if content is None:
                        skipped += 1
                        continue
                    for number, line in enumerate(content.splitlines(), start=1):
                        match = pattern.search(line)
                        if match is None:
                            continue
                        if len(hits) == limit:
                            return SearchResult(tuple(hits), True, skipped)
                        hits.append(SearchHit(
                            entry.path, "content", number,
                            _excerpt(line, match.start(), match.end(), excerpt_chars), stale,
                        ))
            return SearchResult(tuple(hits), False, skipped)
