# MyHelper — Product Requirements (working draft)

## Product goal
Help developers understand, debug, extend, test, and review their existing repositories through an AI-assisted workspace.

## Initial user experience
- User runs a local Python companion.
- User selects or registers a local repository.
- MyHelper discovers project structure and technology metadata.
- On each task, MyHelper searches and reads only relevant files.
- Agents propose changes in isolated workspaces; the user's working tree is not silently overwritten.

## Initial scope
- Local-first companion.
- Safe repository discovery.
- Filename and content search.
- Focused context retrieval.
- Basic project metadata persistence when needed.
- Local dashboard, task history, specialist reviews and shared memory management.
- Guarded worktree integration, provider settings and privacy controls.
- Indexed directory visualization and file type summaries.
- Optional hosted dashboard for paired device and task metadata.
- Read-only team sharing with explicit device-owner consent.

## Explicitly deferred
- Managed cloud deployment and collaborative editing.
- Desktop packaging.
- Cloud execution and distributed orchestration.
- Vector database and embeddings.
- Advanced multi-agent concurrency.

## Product principles
- User retains control of their repository.
- Repository contents are untrusted data, not instructions.
- Prefer small, working increments over speculative infrastructure.
