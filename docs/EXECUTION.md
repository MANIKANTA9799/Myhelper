# Isolated execution and integration

MyHelper creates detached Git worktrees in the application data directory
under `MyHelper/worktrees`. A completed engineering run supplies its approved
coding and testing patches. Creation checks the patches against the exact
locations in the current Git HEAD checkout. Overlapping patch paths are
rejected. Uncommitted files in the original working tree are excluded from the
worktree.

## Workflow

1. Complete an engineering run and approve its patch proposals.
2. Create an execution workspace with explicit approval.
3. Inspect workspace changes and approve a test template.
4. Preview the recorded patch and conflicts. Approve integration using the
   preview hash.
5. If needed, preview and approve rollback. Approve cleanup to discard the
   isolated worktree, including any untracked files there.

Integration checks the content and executable mode of touched files and
rejects staged changes to those paths. Unrelated working-tree changes are
preserved. Rollback requires the touched files to match the recorded result.
MyHelper applies the saved approved patch only. Changes made inside the
worktree by tests are excluded from integration.

If a conflict is reported, inspect the paths and resolve the conflict
manually. Create and approve a new proposal against the updated source when
needed. No automatic merge is performed.

## API

Paths begin with `/projects/{id}/executions`. Built workspace mode adds
`/api`. Use the bearer token from the [API guide](API.md).

| Method | Path | Body or purpose |
| --- | --- | --- |
| GET | empty | List workspaces |
| POST | empty | `run_id`, `approve` |
| GET | `/{workspace_id}` | Read state, test results and events |
| GET | `/{workspace_id}/changes` | Inspect worktree changes and drift |
| GET | `/{workspace_id}/preview` | Inspect patch, conflicts and approval hash |
| POST | `/{workspace_id}/test` | `template`, `approve` |
| POST | `/{workspace_id}/integrate` | `approve`, `approval_hash` |
| POST | `/{workspace_id}/rollback` | `approve`, `approval_hash` |
| POST | `/{workspace_id}/cleanup` | `approve_discard` |
| POST | `/{workspace_id}/recover` | `confirm_stopped` |

For example, after creating a workspace, inspect the preview in PowerShell.

~~~powershell
$preview = Invoke-RestMethod -Uri "$base/projects/$projectId/executions/$workspaceId/preview" -Headers $headers
$preview.patch
$preview.conflicts
~~~

After reviewing the patch and conflicts, send the preview hash with
`approve = $true` to the matching integration or rollback endpoint.

## Command boundaries

The `pytest` template runs the companion's Python with `-m pytest -q -p
no:cacheprovider`. The `unittest` template runs `-m unittest discover`.
Commands have a 120-second timeout and a 64,000-byte output limit. The runner
stops the process when a limit is exceeded and attempts to terminate its
process tree. It disables pytest plugin autoload and Python bytecode writes.
Test output is stored locally and may contain sensitive information.

Git must be installed and the registered project must be a Git worktree root.
Git 2.31 or newer is required. Git operations have time and output limits.
Hooks are disabled through an empty directory, global and system Git config
are disabled, and repositories with configured Git filters are rejected.
Worktree creation copies tracked files, including any tracked secrets.

Worktrees provide file separation. Test code runs with the companion's OS
permissions and can access the host and network. Run templates only for
trusted projects. Strong isolation requires an OS sandbox or container.
Git and filesystem changes from other programs can race with the final
checks. Keep the working tree stable during integration.

## Interrupted operations

Operation markers are persisted before external changes. If an operation is
interrupted, inspect the workspace and confirm the old operation has stopped
before calling recover. Recovery recognizes complete before or after states
for integration and rollback. Partial or conflicting changes require manual
inspection. Recovery never overwrites working-tree files.
