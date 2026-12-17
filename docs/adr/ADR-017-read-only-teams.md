# ADR-017 Read-only team metadata

## Status

Accepted.

## Decision

Use owner-managed teams with expiring, single-use invitation codes. Require
each device owner to opt into sharing that device with each team. Check team
membership on every read. Remove shares when membership or device access ends.

## Consequences

Team members can inspect shared device and task metadata. They cannot control
devices or access repository contents. Invitations are bearer codes, so owners
must deliver them privately. Sharing includes future members of the team.
Member references are opaque. Ownership transfer
and delegated administration remain outside this release.
