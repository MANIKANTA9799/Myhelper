# ADR-012 Evidence-backed project memory

## Status

Accepted.

## Decision

Store private agent values and versioned shared knowledge in SQLite. Agents
submit idempotent proposals through the orchestrator's memory coordinator.
Capture SHA-256 fingerprints of allowed indexed source files and line ranges.
Automatically accept exact evidence matches. Require user review for
interpretations and explicit version checks for conflicting updates.

## Consequences

Shared updates, version history and decision events commit in one transaction.
Private writes use compare-and-swap versions. Reading shared knowledge checks
source freshness. Verification reads source files and can be expensive for
large projects. The filesystem can change after a check.

Fingerprints establish source identity, and exact matching provides a limited
automatic acceptance rule. Semantic claims require review. The local database
is unencrypted. Agent interfaces are logical boundaries within a trusted
process.
