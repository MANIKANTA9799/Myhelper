# ADR-014 Isolated execution and approved integration

## Status

Accepted.

## Decision

Create detached Git worktrees under application data from the project HEAD.
Apply approved specialist patches in the worktree after validating their
locations. Execute only approved test templates with time and output limits.
Integrate the recorded patch after explicit approval and content and staging
checks. Record operations and support guarded rollback.

## Consequences

Uncommitted project files are absent from the isolated checkout. Changed or
staged targets block integration. Test-generated changes are excluded.
Interrupted operations may require manual inspection. Worktrees do not
isolate OS permissions or network access, so test execution requires trust.
