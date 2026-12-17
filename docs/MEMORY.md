# Project and agent memory

The orchestrator supplies each trusted agent with a project and agent scoped
memory interface. Private values are visible within that scope. Shared entries
are project-wide and can only be changed through structured proposals handled
by the memory coordinator.

## Proposal workflow

1. Capture evidence for an indexed, allowed file and an inclusive line range.
   The fingerprint covers the entire decoded UTF-8 file, with any leading BOM
   removed.
2. Submit a key, value, evidence, base version and idempotency key. Use version
   zero for a new entry.
3. An exact whitespace-normalized match to the cited lines is accepted
   automatically. Interpretations and unavailable evidence require review.
4. Review a pending proposal with the expected current version. Approval
   requires current evidence. A version mismatch produces a conflict that can
   be resolved by explicit approval against the current version or rejection.

The verifier checks source identity and quoted text. It cannot establish the
truth of an interpretation. Reusing an idempotency key with different content
fails. Accepted versions and decision events are recorded transactionally.
Private writes also require the expected version. Writing a null value clears
the private value while retaining its version.

Reading a shared entry rechecks its evidence and marks it stale when a file
changes or becomes unavailable. A restored fingerprint can make it fresh again.
The key listing returns keys and versions only. Read each entry for current
freshness. Filesystem changes can occur after verification, so freshness is a
point-in-time observation.

## API

All paths below begin with `/projects/{id}/memory`. The built workspace adds
the `/api` prefix. Use the local bearer token described in the [API guide](API.md).

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/evidence` | Capture `path`, `start_line`, `end_line` |
| GET, PUT | `/private/{agent}/{key}` | Read or write private memory |
| GET, POST | `/proposals` | List or submit proposals |
| POST | `/proposals/{id}/review` | Approve or reject with `expected_version` |
| GET | `/shared` | List shared keys and versions |
| GET | `/shared/{key}` | Read an entry and verify freshness |
| GET | `/shared/{key}/history` | Read accepted versions |
| GET | `/events` | Read recent decision and freshness events |

For a proposal, send `agent`, `idempotency_key`, `key`, `value`,
`evidence` as an array of captured evidence objects, and `base_version`.
Private writes accept `value` and `expected_version`. Reviews accept
`approve` and `expected_version`. Inspect the cited file before approving
an interpretation. Submit a new proposal if evidence has changed.

## Boundaries

Memory, proposals, history and events live in the local unencrypted SQLite
database. Source text is read through the repository's existing privacy and
file access checks. Evidence stores paths, line numbers and hashes. Values and
private notes can contain sensitive information, so avoid storing secrets.

Agents are trusted in-process code. The scoped interface provides logical
separation and does not sandbox Python. Memory is not automatically sent to
models or inserted into chat. Future agents must apply provider consent and
context limits before sending memory externally.
