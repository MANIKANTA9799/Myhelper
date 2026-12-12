# MyHelper — High-Level Design (working draft)

## Initial deployment
A local web interface will eventually communicate with a local Python companion. The first implementation milestone is the companion's repository scanner; the UI and hosted control plane are deferred.

## Logical components
- Companion API: local application boundary.
- Repository Intelligence: discovery, search, context building, optional deep analysis.
- Agent Orchestrator: task planning and coordination (future).
- Memory service: project knowledge and task context (future).

## Repository intelligence strategy
1. Lightweight discovery.
2. On-demand filename/content search.
3. Selective file and comment retrieval.
4. Deeper AST/import analysis only when a task needs it.

## Safety boundaries
- Resolve paths under an explicitly registered project root.
- Do not follow symlinks outside the root.
- Exclude common generated/dependency directories.
- Treat file contents as untrusted data.
- Never silently overwrite user changes.

## Future concurrency direction
Agent changes should be isolated from the user's working tree. Git worktrees and serialized integration are candidates for a later milestone, not part of the scanner.
