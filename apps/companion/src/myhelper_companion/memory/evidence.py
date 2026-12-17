from dataclasses import asdict, dataclass
import hashlib
from pathlib import Path
import re

from myhelper_companion.repository.content import read_project_text
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.repository.scanner import ScanError
from myhelper_companion.repository.search import ProjectNotIndexedError, RepositorySearcher


@dataclass(frozen=True)
class Evidence:
    path: str
    start_line: int
    end_line: int
    sha256: str

    def __post_init__(self):
        parts = self.path.split("/")
        if (not self.path or len(self.path) > 1024 or "\\" in self.path or ":" in self.path
                or any(part in ("", ".", "..") for part in parts)):
            raise ValueError("Evidence path must be a relative project path")
        if not 1 <= self.start_line <= self.end_line < self.start_line + 200:
            raise ValueError("Invalid evidence line range")
        if not re.fullmatch(r"[a-f0-9]{64}", self.sha256):
            raise ValueError("Invalid evidence fingerprint")

    def as_dict(self) -> dict:
        return asdict(self)


class EvidenceUnavailable(ValueError):
    pass


class EvidenceVerifier:
    def __init__(self, index: RepositoryIndexer):
        self.index = index
        self.searcher = RepositorySearcher(index)

    def _files(self, project_id: int, paths: set[str]) -> dict[str, str]:
        project = self.index.get_registered(project_id)
        if project is None:
            raise EvidenceUnavailable("Project not found")
        contents = {}
        try:
            with self.searcher.indexed_files(Path(project.root), expected_root=Path(project.root)) as (root, files):
                for item in files:
                    if item.entry.path in paths:
                        text = read_project_text(root, item.entry, self.index.config.max_file_size_bytes)
                        if text is not None:
                            contents[item.entry.path] = text
                        if len(contents) == len(paths):
                            break
        except (OSError, ScanError, ProjectNotIndexedError, RuntimeError, ValueError) as exc:
            raise EvidenceUnavailable("Project evidence is unavailable") from exc
        return contents

    @staticmethod
    def _fingerprint(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def capture(self, project_id: int, path: str, start_line: int, end_line: int) -> Evidence:
        Evidence(path, start_line, end_line, "0" * 64)
        text = self._files(project_id, {path}).get(path)
        if text is None or end_line > len(text.splitlines()):
            raise EvidenceUnavailable("Evidence file or lines are unavailable")
        return Evidence(path, start_line, end_line, self._fingerprint(text))


    def verify(self, project_id: int, evidence: tuple[Evidence, ...]) -> tuple[bool, str]:
        if not evidence:
            return False, ""
        try:
            contents = self._files(project_id, {item.path for item in evidence})
        except EvidenceUnavailable:
            return False, ""
        excerpts = []
        for item in evidence:
            text = contents.get(item.path)
            if text is None or self._fingerprint(text) != item.sha256:
                return False, ""
            lines = text.splitlines()
            if item.end_line > len(lines):
                return False, ""
            excerpts.extend(lines[item.start_line - 1:item.end_line])
        return True, " ".join(" ".join(excerpts).split())
