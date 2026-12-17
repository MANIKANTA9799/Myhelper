# Optional cloud dashboard

The companion works locally without the cloud service. The optional service
shows read-only device and run metadata for an individual account. Publishing
requires explicit pairing and a separately started companion process.

## Data flow

The companion initiates HTTPS requests to the configured origin. A signed-in
user approves a short-lived pairing code. The resulting device credential is
stored in the OS credential store. The publisher sends project counts and up to
200 run records containing pseudonymous run and project IDs, workflow, status
and update time. IDs are derived with the device credential. The payload excludes
paths, project names, task requests, source, patches, conversations and model
keys. Device names are supplied by the user and visible to the account.

The service stores the latest snapshot per device in SQLite. Each upload replaces
the previous snapshot. Revocation immediately deletes the device and its shares.
Devices expire 30 days after their last successful upload, or after pairing if
they never uploaded. Expiry deletes the device, credential hash, snapshot and
team shares. An expired device must pair again. The service sweeps at startup
and hourly, and checks expiry during database operations. Team membership is
retained. Protect the database and backups as account data. Backup copies and
filesystem snapshots require their own retention policy. Application-level
encryption is not provided. The companion has no inbound cloud command channel.

## Configure the service

Install both packages in a Python 3.10+ virtual environment.

```powershell
python -m pip install -e "./apps/companion[dev]" -e "./apps/cloud"
```

Register a confidential OpenID Connect client with your identity provider.
Set its redirect URI to the public origin followed by `/auth/callback`. The
provider must support authorization code flow, S256 PKCE and an asymmetric
RS256, ES256 or PS256 ID token. Configure these environment variables through
your secret manager or local environment.

| Variable | Value |
| --- | --- |
| `MYHELPER_CLOUD_URL` | Public HTTPS origin, for example `https://cloud.example.com` |
| `MYHELPER_OIDC_ISSUER` | Exact issuer URL from provider discovery |
| `MYHELPER_OIDC_CLIENT_ID` | Registered client ID |
| `MYHELPER_OIDC_CLIENT_SECRET` | Client secret |
| `MYHELPER_SESSION_SECRET` | Random secret of at least 32 characters |
| `MYHELPER_CLOUD_DATABASE` | Private writable SQLite path |

For a separately managed deployment, start one service instance behind a TLS reverse proxy.

```powershell
python -m uvicorn myhelper_cloud.app:app_factory --factory --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers
```

The proxy must preserve the public Host header and terminate TLS. Restrict access
to the backend. If enabling proxy headers for per-client rate limits, trust only
the actual proxy IP. Apply request and rate limits at the ingress as well.
Use a persistent private database volume. This SQLite implementation is for a
single instance. Multi-instance deployment needs shared storage and rate limits.

For loopback development only, set `MYHELPER_ALLOW_LOCAL_HTTP=1` and use
`http://localhost:8000` as the cloud origin. The identity provider must allow the
localhost callback. HTTPS remains required for non-loopback URLs.

## Pair and publish

```powershell
python -m myhelper_companion.cloud_link --server https://cloud.example.com pair --name "My laptop"
python -m myhelper_companion.cloud_link --server https://cloud.example.com sync --once
```

Open the displayed pairing page, sign in and verify the code and device name
before approving. For loopback development, add `--allow-local-http` before
the command. Omit `--once` to publish every 30 seconds in the foreground.
Use `sync --database PATH` when the companion uses a custom database. Stop the
publisher with Ctrl+C. A failed upload stops the publisher without changing
local work. Revoke a device in the cloud dashboard and run `forget` to remove
its local credential.

## Security boundaries

Authlib validates the signed ID token, issuer, audience, nonce and OAuth state.
The service uses secure, HTTP-only cookies on HTTPS, server-side sessions,
CSRF tokens for browser changes, bounded request bodies and basic rate limits.
Device codes expire after ten minutes and are consumed once. Device tokens
are hashed in the cloud database and can publish metadata only. Session and
OIDC secrets must be kept private. Provider access tokens are not retained.

Account ownership is derived from issuer and subject. Device records are scoped
to that owner. Team members see only devices explicitly shared by their owners.
Validate your managed identity provider, TLS, ingress limits and recovery
procedures before production use.

See [ADR-016](adr/ADR-016-optional-cloud.md) for the design decision.

## Service endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/login`, `/auth/callback` | Start and complete OIDC sign-in |
| GET | `/`, `/pair` | Account dashboard and pairing form |
| POST | `/pair/inspect`, `/pair/approve` | Inspect and approve a device using a session and CSRF token |
| POST | `/devices/revoke`, `/logout` | Revoke a device or end the browser session |
| POST | `/device/start` | Request a ten-minute pairing code with a device name |
| POST | `/device/token` | Exchange the device code once after approval |
| POST | `/device/snapshot` | Publish a validated snapshot with a device bearer token |
| GET | `/teams`, `/teams/{id}` | View memberships and shared metadata |
| POST | `/teams/create`, `/teams/invite`, `/teams/invite/cancel` | Owner-managed teams and invitations |
| POST | `/teams/join/inspect`, `/teams/join`, `/teams/leave` | Inspect, join or leave a team |
| POST | `/teams/share`, `/teams/remove`, `/teams/delete` | Device-owner sharing and owner-managed membership |

The pairing protocol is specific to MyHelper. The [OAuth security guidance](https://www.rfc-editor.org/rfc/rfc9700.html)
and [Authlib Starlette integration](https://docs.authlib.org/en/stable/oauth2/client/web/starlette.html)
inform the browser sign-in implementation.

## Local TLS staging check

Install the Python packages above and Node.js 22.12 or newer. From the root run
the following commands in the virtual environment.

```powershell
npm.cmd ci --prefix scripts/staging-oidc --ignore-scripts
python scripts/cloud_staging.py
```

The check starts a loopback-only [oidc-provider](https://github.com/panva/node-oidc-provider)
server and the cloud app with temporary TLS certificates. It verifies sign-in,
invalid state rejection, pairing, a synthetic companion snapshot, team sharing,
membership removal and revocation.
The test trusts its temporary CA only in the test processes. It stops its own
servers and removes temporary files on success. Failed runs retain diagnostics
and private test keys under `.local-staging` for inspection. The fixture uses
in-memory identity storage and is for staging only. It does not verify a
managed provider or production ingress.

The default ports are 18443 and 18444. Override them with `--cloud-port` and
`--issuer-port` when necessary. The test requires no external account.

## Single-instance private staging

The private launcher binds one TLS-enabled process to IPv4 loopback. Run it on
the staging machine and access it there using the configured hostname and port.
It requires an HTTPS origin such as `https://localhost:8443`, an absolute private
SQLite file path, and a PEM certificate chain and matching private key. The
certificate must be trusted by the browser and cover the hostname in the origin.
Register `https://localhost:8443/auth/callback` with the identity provider when
using that example origin. Configure the environment variables listed above via
your secret manager. Leave `MYHELPER_ALLOW_LOCAL_HTTP` unset.

```powershell
python -m myhelper_cloud.private_staging --cert C:\private\server.pem --key C:\private\server-key.pem --check
python -m myhelper_cloud.private_staging --cert C:\private\server.pem --key C:\private\server-key.pem
```

`--check` validates local configuration and the certificate/key pair. It does
not contact the identity provider or check browser trust. `/healthz` reports
process health. Verify sign-in, pairing and sharing with the actual provider
before accepting the deployment. Restrict filesystem access to the database,
key and environment secrets using OS permissions. Configure protected backups
and test restoration. The launcher disables proxy headers and access logs.
Remote access requires a separately designed private ingress and TLS setup.

## Read-only teams

Open Teams from the dashboard to create a team. The owner creates a single-use
invitation, valid for 24 hours, and shares its code privately with the intended
member. Anyone holding the code can redeem it after signing in. Members inspect
the team name and confirm joining. The owner can cancel unused invitations,
remove members or delete the team. Members can leave at any time.

Joining exposes no devices. Each device owner explicitly selects **Share metadata
with** a team on the dashboard. Members can view the shared device name, project
count and run metadata. They cannot run commands, inspect source or manage the
device. Current and future members can see a shared device. Stop sharing at any
time. Removing a member clears that member's shares,
and revoking a device removes all of its shares. Rejoining requires fresh sharing
approval. Member references are opaque IDs that members can share with the owner
to identify their membership.

Team access uses account membership checks on every request. Invitations are stored
as hashes and their codes appear only at creation. See [ADR-017](adr/ADR-017-read-only-teams.md).
