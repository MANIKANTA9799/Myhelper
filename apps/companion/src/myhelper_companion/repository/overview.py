from collections import Counter
from pathlib import PurePosixPath

from myhelper_companion.repository.indexer import RepositoryIndexer


def project_overview(index: RepositoryIndexer, project_id: int) -> dict | None:
    """Summarize indexed directory containment and file types without reading source."""
    with index.database.connect() as connection:
        connection.execute("BEGIN")
        try:
            project = connection.execute(
                "SELECT root, indexed_at_ns FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if project is None:
                return None
            directories, suffixes = Counter(), Counter()
            for row in connection.execute("SELECT path, suffix FROM files WHERE project_id = ?", (project_id,)):
                parts = PurePosixPath(row["path"]).parts
                directories[parts[0] if len(parts) > 1 else None] += 1
                suffixes[row["suffix"].lower() or "(no extension)"] += 1
        finally:
            connection.rollback()
    ordered = sorted(directories.items(), key=lambda item: (-item[1], item[0] or ""))
    nodes = [{"path": name, "label": name or "Root files", "file_count": count}
             for name, count in ordered[:10]]
    if len(ordered) > 10:
        nodes.append({"path": None, "label": "Other directories", "file_count": sum(n for _, n in ordered[10:])})
    return {"project_id": project_id, "root": project["root"],
            "indexed_at_ns": str(project["indexed_at_ns"]) if project["indexed_at_ns"] else None,
            "file_count": sum(directories.values()), "directories": nodes,
            "file_types": [{"suffix": s, "count": n} for s, n in
                           sorted(suffixes.items(), key=lambda item: (-item[1], item[0]))[:8]]}
