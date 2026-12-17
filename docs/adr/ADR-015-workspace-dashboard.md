# ADR-015 Local engineering workspace dashboard

## Status

Accepted.

## Decision

Open the React workspace on a project dashboard. Provide views for workflows,
repository structure, shared memory and privacy controls. Poll the local API for
task and memory state. Require explicit actions for reviews, cloud sends and
working-tree integration. Summarize directory containment from indexed metadata.

## Consequences

Polling keeps the first release simple and works with the existing local API.
Updates appear after the polling interval. The directory view has no dependency
analysis. The UI relies on backend checks for versions, approvals and conflicts.
