"""Run a read-only workflow smoke test with an isolated temporary database."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from myhelper_companion.llm.config import ProviderSettings
from myhelper_companion.orchestration import Orchestrator
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.storage.database import Database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--show-results", action="store_true", help="Print summaries, test cases and findings")
    parser.add_argument("--request", default="Investigate repository indexing and suggest improvements. "
                        "Include relevant files and tests. Do not modify any files.")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="myhelper-check-") as directory:
        index = RepositoryIndexer(Database(Path(directory) / "test.sqlite3"))
        project = index.register(args.project.resolve())
        index.refresh(args.project.resolve())
        service = Orchestrator(index)
        service.specialists.providers.configure(ProviderSettings("ollama", args.model))
        run = service.create(project.id, args.request, workflow="engineering")
        for role in ("research", "planning", "coding", "testing", "review"):
            draft = service.specialists.prepare(project.id, run["id"])
            if draft["role"] != role:
                raise SystemExit("Unexpected specialist")
            run = service.specialists.send(project.id, run["id"], draft["id"], allow_external=False)
            task = next(t for t in run["tasks"] if t["agent"] == role)
            print(role, task["status"], task["error"] or "", flush=True)
            if task["status"] != "succeeded":
                raise SystemExit(1)
            print("Sources:", sorted({s["path"] for s in task["result"]["sources"]}), flush=True)
            if args.show_results:
                print(json.dumps({key: task["result"][key] for key in
                                  ("summary", "findings", "steps", "test_cases", "no_changes_reason")
                                  if key in task["result"]}, ensure_ascii=False), flush=True)
            if task["result"].get("quality_warnings"):
                print("Quality warnings:", task["result"]["quality_warnings"], flush=True)
            if task["result"].get("patch"):
                print("Stopped for patch review; no changes applied.", flush=True)
                raise SystemExit(1)
            pending = [r for r in run["reviews"] if r["status"] == "pending"]
            for review in pending:
                if "patch" in review["reason"].lower():
                    print("Stopped for patch review; no changes applied.", flush=True)
                    raise SystemExit(1)
                # Simulate review only in the disposable test database.
                run = service.review(project.id, run["id"], review["id"], approve=True)
        print("PASS: all five specialists validated; no project changes applied.", flush=True)


if __name__ == "__main__":
    main()
