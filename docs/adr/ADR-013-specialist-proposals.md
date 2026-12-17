# ADR-013 Coordinated specialist proposals

## Status

Accepted.

## Decision

Run research, planning, coding, testing and review specialists sequentially
through the configured provider. Each role has a structured output contract.
Prepare each request for inspection and bind cloud consent to that draft.
Require human review for patches and uncertain outputs. Enforce source window
and patch validation before storing artifacts.

## Consequences

The workflow can produce reviewable changes without executing commands or
writing project files. Review decisions and artifacts persist with task
attempts. Unknown capability requirements fail closed. Provider metadata
coverage limits which requirements can be verified.

Patch validation supports modifications within supplied source windows and
policy checked new files. Execution, worktree isolation and integration remain
for the next phase. Source and filesystem state can change after validation.
