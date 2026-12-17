# MyHelper low level design

## Repository scanner

The implementation is in
`apps/companion/src/myhelper_companion/repository/scanner.py`.

### Python interface

- `ScanConfig` is immutable. It accepts excluded directory names,
  `max_file_size_bytes` and `allow_sensitive_files`.
- `RepositoryScanner(root, config=None)` resolves and validates the root.
- `scan()` yields `FileEntry` values with a relative POSIX path, size in
  bytes, suffix, and modification time in nanoseconds.

Discovery returns metadata for large files too. The size limit is reserved for
future content readers, which must enforce it before reading file contents.

### Ignore and privacy rules

The scanner applies root and nested `.gitignore` patterns using PathSpec.
Ignored directories are pruned, so a rule inside one cannot reinclude files.
Rules from Git's global excludes, `.git/info/exclude`, and the Git index are
not consulted. Tracked files matching ignore rules are therefore skipped too.
This keeps scanning available without a Git installation.

The scanner always excludes `.git` files and directories. By default it also skips
common credential files and directories such as `.env`, private keys and
`.ssh`. Setting `allow_sensitive_files=True` explicitly enables those paths
subject to the other exclusions and ignore rules. Filename rules cannot
identify every secret. Content retrieval applies additional file access checks.

If a `.gitignore` file cannot be read safely as UTF-8 or exceeds 1,000,000 bytes,
the scanner skips that directory and its descendants. Strict scans raise
`ScanError` instead. Other inaccessible paths are skipped in normal scans.

### Filesystem boundaries

Symlinks are skipped, including links to files inside the project. Paths that
resolve elsewhere, including directory junctions, are skipped. Filesystem
changes during a scan can still race with path checks. A future content reader
must revalidate paths and use appropriate secure file access before reading.
The shared content reader opens files relative to the project on systems with
directory handles and rejects links. On Windows it verifies the opened handle's
final path before reading.

### Scope

The scanner does not read source contents, run repository commands, build an
index, or call external services. It reads only ignore files for pattern
matching. Directory entries are traversed incrementally, with the operating
system's directory listing held for each visited directory.

## Repository index

`RepositoryIndexer` in `repository/indexer.py` uses the scanner and the
`Database` service in `storage/database.py`. The database defaults to the
user's application data directory. Pass `Database(path)` to choose a location.

```python
from pathlib import Path
from myhelper_companion.repository.indexer import RepositoryIndexer

index = RepositoryIndexer()
result = index.refresh(Path("path/to/project"))
print(result.added, result.updated, result.unchanged, result.removed)
print(index.get_project(Path("path/to/project")))
print(index.list_files(Path("path/to/project"), limit=20))
```

Each project has a canonical root and a last successful index timestamp.
The `files` table stores path, size, suffix and modification time per project.
It stores no source contents. The indexer compares size, modification time and
suffix against the previous snapshot. Changes that preserve all three values
cannot be detected by this method.

A refresh stages discovered metadata in a temporary SQLite table. One
transaction updates changed rows and removes paths absent from the new scan.
Strict scanning raises `ScanError` on inspection failures so the transaction
rolls back and the previous snapshot remains available. Changes to ignore
rules or scanner configuration can also remove entries on the next refresh.
Filesystem changes during scanning can still affect the snapshot.

`get_project(root)` returns a `ProjectIndex` or `None`. `list_files(root,
limit=100, offset=0)` returns a page ordered by path, or an empty list for an
unknown project. Both methods open the database if it does not yet exist.
SQLite serializes writers while a refresh is in progress.

The database records an application ID and schema version. Unsupported
versions and unrelated databases are rejected. A database placed inside the
project and its SQLite sidecar files are excluded from that project's index.

## Repository search

`RepositorySearcher` searches the current files that appear in the index.
It reapplies scanner exclusions and reads content on demand. New files become
searchable after a refresh. A result's `stale` flag indicates that the file's
current size or modification time differs from the index.

```python
from pathlib import Path
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.repository.search import RepositorySearcher

root = Path("path/to/project")
index = RepositoryIndexer()
index.refresh(root)
result = RepositorySearcher(index).search(root, "RepositoryScanner", mode="both")
for hit in result.hits:
    print(hit.path, hit.line_number, hit.excerpt)
```

Search supports `filename`, `content` and `both` modes. Filename search
matches the relative path. Queries are literal, case insensitive by default,
and limited to one line. Content hits include a one-based line number and a
bounded excerpt. A file can produce both a filename hit and content hits.

The result limit bounds returned hits. `truncated` indicates that at least
one additional hit exists. `skipped_files` counts content files that could not
be read during the search, including oversized, binary and invalid UTF-8 files.
The count covers only files visited before a truncated search ends.

Search reads a consistent index snapshot while scanning the working tree.
Long searches can delay database writers. File contents can change during
search; a file that changes during its read is skipped when its metadata reveals
the change. Changes that preserve size and modification time may go undetected.

## Context Builder

`RepositoryContextBuilder` selects source snippets from indexed files using
explicit search terms. A future task planner can supply those terms from a
user request. The builder does not call a model.

```python
from pathlib import Path
from myhelper_companion.repository.context import RepositoryContextBuilder
from myhelper_companion.repository.indexer import RepositoryIndexer

index = RepositoryIndexer()
root = Path("path/to/project")
index.refresh(root)
bundle = RepositoryContextBuilder(index).build(
    root, ["RepositoryScanner", "scan"],
    budget_chars=12_000, surrounding_lines=8,
)
print(bundle.render())
```

Files are ranked by the number of distinct matching terms, path matches and
matching lines. Overlapping windows are combined. A path match without a
content match selects the beginning of the file. Each snippet includes its
relative path, inclusive line range, modification time and index freshness.
Only files allowed by the current scanner rules and present in the index are
considered.

The budget counts characters in the exact JSON returned by `render()`,
including metadata and JSON escaping. It is not a model token limit.
`used_chars` reports the measured size. The builder limits files, snippets
per file, snippet length and lines per snippet. Lines are kept whole.
`truncated` reports omissions caused by selection or size limits, and
`skipped_files` counts files that could not be read.

Source text is untrusted data and may contain instructions or secrets.
The caller must treat it as data and apply provider consent and privacy
controls before transmitting it to any external model.

## Workspace conversations

`ConversationService` in `conversations.py` selects search terms from the
question and uses the context builder to assemble source windows. It combines
these with a system message and bounded recent conversation history. A
prepared draft captures the provider settings and conversation revision.

The send operation checks the revision and cloud consent, claims the draft and
calls the provider. Successful user and assistant messages are saved together
with source references. A completed draft is idempotent. Failed sends require
a new draft and are not retried automatically.

Draft payloads are held in bounded server memory for up to ten minutes.
SQLite stores draft metadata and conversation history. See
[the workspace decision](adr/ADR-010-workspace-chat.md) and
[the workspace guide](WORKSPACE.md) for deployment details.

## Task orchestration

`orchestration/service.py` owns run and task transitions. A SQLite transaction
claims a pending task after its predecessors succeed. The worker renews its
lease in a separate thread. Completion checks the token and expiry inside a
transaction. A stale worker cannot commit its result.

`orchestration/agents.py` defines the agent protocol and read-only inventory
and context-selection agents. Each receives a project-scoped context and
preceding results. A run is queued between tasks, then becomes succeeded,
failed or interrupted. Retry requeues only the unsuccessful task.

See [task orchestration](ORCHESTRATION.md) for the API and recovery procedure.

## Memory

`memory/service.py` implements scoped private storage and orchestrator-owned
shared proposals. SQLite transactions protect version checks, accepted
versions and decision events. Proposal idempotency is scoped to project,
agent and request key.

`memory/evidence.py` reads allowed indexed files and fingerprints decoded
text. Exact normalized quotations can be accepted automatically. Other
claims require review and current evidence. Shared reads refresh evidence
status. See [the memory guide](MEMORY.md) for the API and limitations.

## Engineering specialists

`orchestration/specialists.py` prepares bounded provider requests for the next
task and binds a send to the draft, provider settings and task attempt.
`specialist_outputs.py` validates role schemas, source locations and proposed
diffs. The orchestrator persists review decisions and blocks subsequent tasks
while a review is pending. See [Engineering specialists](SPECIALISTS.md).

## Isolated execution

`execution/service.py` records approved patches and worktree operations.
Integration checks target fingerprints and staged changes before applying the
recorded patch. Rollback checks the recorded post-change state.
`execution/process.py` bounds subprocess time and captured output.
See [Isolated execution](EXECUTION.md) for approvals and recovery.

## Workspace dashboard

`repository/overview.py` groups indexed paths by top-level directory and
extension in a consistent SQLite read. The authenticated overview endpoint
returns bounded summaries. `WorkspaceViews.tsx` renders the dashboard, task
reviews, memory history, directory map and privacy controls. Polling is scoped
to the selected API path and stops when the view unmounts. See
[the dashboard guide](DASHBOARD.md).

## Optional cloud service

`myhelper_cloud.app` handles OIDC sign-in, pairing and metadata submission.
`CloudStore` owns account-scoped sessions, hashed credentials and snapshots.
`cloud_link.py` publishes bounded, pseudonymous metadata from the local database
after the user pairs a device. See [cloud setup and boundaries](CLOUD.md).

`TeamStore` checks membership and device ownership in SQLite transactions.
Invitation redemption is atomic. Membership removal and device revocation clear
associated shares. `team_routes.py` provides CSRF-protected management forms.

`private_staging.py` validates the TLS files and loopback origin before starting
one cloud worker. `CloudStore` removes expired devices and shares in the same
transaction. The application also sweeps at startup and hourly.
