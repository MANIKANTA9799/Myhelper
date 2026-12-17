# ADR-016 Optional metadata control plane

## Status

Accepted for the initial hosted release.

## Decision

Keep local operation independent. Add a separate FastAPI service using managed
OpenID Connect sign-in and short-lived device pairing. The companion publishes
only pseudonymous, read-only task metadata over outbound HTTPS after explicit
setup. Store device credentials in the OS credential store and hash them on
the server. Scope device access to the authenticated account.

## Consequences

The cloud cannot execute commands or retrieve repository contents. Individual
accounts use an owner identifier derived from issuer and subject. A future
team model can introduce memberships and authorization checks. SQLite and local
rate limits constrain the service to a single instance. Production deployment
requires a TLS ingress and a configured identity provider.
