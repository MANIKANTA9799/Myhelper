# ADR-008 Local API boundary

## Status

Accepted for the initial backend.

## Decision

Expose the companion through FastAPI. The CLI binds to IPv4 loopback and
requires a bearer token. Validate the Host header, disable cross origin access,
and address projects by registered ID after the initial registration.

## Consequences

The token grants access to all registered projects for that server. The default
token lasts for the server process. The API uses local HTTP and assumes a
trusted machine. A future browser UI needs an explicit origin and token
handoff design before cross origin access can be enabled.
