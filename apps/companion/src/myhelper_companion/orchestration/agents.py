from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from myhelper_companion.conversations import retrieval_terms
from myhelper_companion.memory.service import AgentMemory
from myhelper_companion.repository.context import RepositoryContextBuilder
from myhelper_companion.repository.indexer import ProjectRootChangedError, RepositoryIndexer
from myhelper_companion.repository.search import ProjectNotIndexedError


@dataclass(frozen=True)
class AgentContext:
    project_id: int
    root: Path
    request: str
    task_id: int
    prior_results: tuple[dict, ...]
    memory: AgentMemory | None = None


class Agent(Protocol):
    """Read-only task handler. Results must be JSON-serializable."""

    def execute(self, context: AgentContext) -> dict: ...


class RepositoryInventoryAgent:
    def __init__(self, index: RepositoryIndexer):
        self.index = index

    def execute(self, context: AgentContext) -> dict:
        if context.root.resolve(strict=True) != context.root:
            raise ProjectRootChangedError("Registered project root has changed")
        project = self.index.get_registered(context.project_id)
        if project is None or project.indexed_at_ns is None:
            raise ProjectNotIndexedError("Project must be indexed first")
        with self.index.database.connect() as connection:
            rows = connection.execute("""
                SELECT suffix, COUNT(*) AS count FROM files
                WHERE project_id = ? GROUP BY suffix ORDER BY count DESC, suffix LIMIT 20
            """, (context.project_id,)).fetchall()
        return {"file_count": project.file_count, "indexed_at_ns": str(project.indexed_at_ns),
                "suffix_counts": {row["suffix"]: row["count"] for row in rows}}


class ContextSelectionAgent:
    def __init__(self, index: RepositoryIndexer):
        self.builder = RepositoryContextBuilder(index)

    def execute(self, context: AgentContext) -> dict:
        terms = retrieval_terms(context.request)
        if not terms:
            return {"terms": [], "sources": [], "truncated": False}
        bundle = self.builder.build(context.root, terms, expected_root=context.root)
        # Persist evidence locations without copying source contents into task results.
        return {
            "terms": terms,
            "sources": [{"path": s.path, "start_line": s.start_line, "end_line": s.end_line}
                        for s in bundle.snippets],
            "truncated": bundle.truncated,
            "skipped_files": bundle.skipped_files,
        }
