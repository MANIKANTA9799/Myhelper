# ADR-018 — Private staging and retention

## Decision

Run private staging as one TLS-enabled process bound to IPv4 loopback. Require
an explicit HTTPS loopback origin, an absolute SQLite path and a matching PEM
certificate and key. Keep the managed OIDC client configuration in environment
secrets. Disable access logging and proxy headers in this launcher.

Delete device metadata after 30 days without a successful upload. A device that
has never uploaded expires 30 days after pairing. Delete device shares and
credential hashes with the device. Check expiry during database operations and
sweep on startup and hourly. Revocation deletes the device immediately.

## Consequences

Expired devices must pair again. Team membership survives device expiry.
Database backups and filesystem snapshots need separate retention controls.
The launcher is intended for access on the staging host. Remote access requires
a separately configured private ingress. SQLite and in-process maintenance
assume a single instance.
