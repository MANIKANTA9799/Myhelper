# ADR-011 Sequential task orchestration

## Status

Accepted as the initial implementation. The recommended defaults were used
for this phase pending further review.

## Decision

Create deterministic plans with ordered tasks. Execute one task per run at a
time using in-process agent interfaces. Persist run state, task attempts,
leases and events in SQLite. Renew leases with heartbeats and fence completion
using a unique claim token. Recover expired tasks into an interrupted state
and require an explicit retry.

## Consequences

Plans are reproducible and recovery is inspectable. A process crash can leave
a task running until its lease expires and recovery is requested. Heartbeats
detect lost ownership, and fencing prevents stale results from being committed.
Execution of arbitrary side effects cannot be undone by fencing.

LLM-generated plans and parallel tasks may be added when their validation,
approval and dependency rules are defined. The first agents are read-only and
do not invoke external models.
