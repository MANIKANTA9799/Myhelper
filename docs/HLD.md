# MyHelper — High-Level Design (working draft)

## Initial deployment
The React workspace communicates with a local Python companion.
The companion currently provides repository scanning, SQLite metadata indexing,
on-demand repository search, context selection and configurable LLM providers.
The local FastAPI boundary exposes these capabilities through registered
project IDs. The workspace supports project management, model settings and
repository-aware conversations. An optional hosted service displays paired
device metadata through managed identity and outbound publishing.

## Logical components
- Companion API: local application boundary.
- Workspace and conversation service: project selection, chat history and
  preparation of repository-aware model requests.
- Repository Intelligence: discovery, search, context building, optional deep analysis.
- Agent Orchestrator: deterministic task planning, sequential execution,
  heartbeats and explicit recovery.
- Engineering specialists: structured research, planning, coding, testing and
  review artifacts with human approval gates.
- Execution service: detached worktrees, bounded test templates, guarded
  integration and rollback.
- Memory coordinator: private agent state, evidence-backed shared knowledge,
  proposal review and version history.
- Provider manager: selects an adapter and enforces external request consent.
- Workspace dashboard: displays project activity, indexed structure, workflow
  reviews, shared memory and privacy controls through the local API.
- Optional cloud service: authenticates individual accounts and displays
  account-scoped device snapshots. Companions initiate all communication.
- Read-only teams: owners manage membership and device owners approve sharing
  each device with a team.

## Repository intelligence strategy
1. Lightweight discovery.
2. Persist file metadata and compare it on refresh.
3. On-demand filename/content search.
4. Select bounded source windows with file and line evidence.
5. Deeper AST/import analysis only when a task needs it.

## Safety boundaries
- Resolve paths under an explicitly registered project root.
- Do not follow symlinks outside the root.
- Exclude common generated/dependency directories.
- Treat file contents as untrusted data.
- Never silently overwrite user changes.
- Bind the companion to loopback and require a bearer token for API requests.
- Validate the Host header and leave cross origin access disabled by default.

## Execution boundary
The execution service uses detached Git worktrees and guarded integration.
Worktrees share operating-system permissions with the companion.
