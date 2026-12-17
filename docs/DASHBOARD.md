# Engineering workspace dashboard

The workspace opens on the selected project's dashboard after connecting to the
local companion. Start the app using the [workspace guide](WORKSPACE.md).

## Explore the workspace

1. Add a project and index it. Use the project selector to switch repositories.
2. The dashboard shows indexed files, active runs, workspaces, pending memory
   reviews and recent activity. Select a run to open its task details.
3. Workflows creates engineering runs. Prepare each specialist request, inspect
   the messages, and send it. OpenAI requests require explicit consent. Review
   artifacts before approving or rejecting them. Completed runs can create a
   worktree, run approved test templates and preview integration or rollback.
4. Architecture shows indexed top-level directory containment and file types.
   Refresh the index after changing files, then refresh the view.
5. Memory shows proposals, evidence, current versions, freshness and version
   history. Approve or reject proposals explicitly. Conflicts require review
   against the current version.
6. Privacy shows provider network access and local storage boundaries. Model
   settings manages provider configuration.

## Implementation and limits

The React views call the authenticated local API. `usePoll` refreshes run and
memory state periodically, stopping its timer when a view is closed. Dashboard
counts use the API's most recent 200 runs, workspaces and proposals. The
architecture map groups indexed paths and file extensions. It does not analyze
imports or infer dependencies. The overview endpoint reads index metadata only.

The companion stores workspace data in local SQLite without application-level
encryption. Worktrees share the user's operating-system permissions. Test
templates execute project code, so review the project before running them.
See [execution](EXECUTION.md), [memory](MEMORY.md) and [providers](LLM.md) for
their approval and recovery boundaries.
