# Testing

Install the companion's development dependencies from the repository root.

```powershell
python -m pip install -e "./apps/companion[dev]"
python -m pytest
```

The root configuration discovers both scanner suites. Tests cover root
validation, metadata, exclusions, nested ignore rules, sensitive paths,
symlinks and lazy iteration over a simulated large repository.

Index tests cover persistence, change detection, deletion, project isolation,
transaction rollback and database ownership checks.

Search tests cover literal matching, line excerpts, stale indexes, current
exclusions, read limits and invalid input.

Context tests cover ranking, overlapping windows, source references, JSON
budget accounting, privacy rules and truncation.

API tests cover authentication, Host validation, project registration, indexing,
search, context and changed root handling through the ASGI application.

Provider tests use mock HTTP and credentials. They cover consent, local
endpoints, failure handling, credential storage boundaries and database migration.

Symlink tests are skipped when the operating system or account cannot create
links. Run them on a machine with symlink permissions for full coverage.

Conversation tests cover project isolation, draft preparation, consent,
configuration changes, duplicate sends and persistence. Web app tests cover
same-origin routing, authentication and security headers.

From `apps/web`, run the frontend checks.

```powershell
npm.cmd ci
npm.cmd test
npm.cmd run build
```

Frontend tests cover path and source labels, API request headers and errors.
Overview tests cover authentication, project isolation, bounded directory groups
and metadata-only responses.

Install `./apps/cloud` to run the optional cloud tests. They cover pairing,
expiry, CSRF, account isolation, revocation, metadata minimization and signed
OIDC token validation using a test key. Live identity providers and TLS ingress
require separate deployment verification.
Team tests cover membership isolation, device consent, invitation expiry and
concurrent redemption, removal and deletion. The TLS staging runner also checks
sharing between two signed-in test accounts.

Retention tests cover the 30-day boundary, inactive devices that never uploaded,
active devices, revoked credentials, share deletion and staging validation.
The private staging launcher is exercised by `python scripts/cloud_staging.py`.
Provider tests use mocks and do not verify a live model installation or account.

Orchestration tests cover sequential execution, persisted evidence, project
isolation, heartbeat renewal, concurrent claims, lease fencing, explicit retry,
failure redaction, API authentication and schema migration.

Memory tests cover evidence verification and freshness, private scope,
idempotency, concurrent version conflicts, review, history, API authentication
and schema migration.

Specialist tests use a mock provider to cover the full workflow, review gates,
cloud consent, capability requirements, patch validation and migration.

Execution tests create temporary Git repositories and cover worktree creation,
test templates, staged and working-tree conflicts, rollback, drift and process
limits. Git is required for these tests.
