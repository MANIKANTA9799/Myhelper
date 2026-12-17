# ADR-005 Local repository index

## Status

Accepted.

## Decision

Store repository metadata in SQLite under the user's application data directory.
Compare file size and modification time on refresh. Remove entries missing from
a completed scan. Stage results and apply them in a single transaction.

## Consequences

The index works locally without a service or vector database. Metadata comparison
is inexpensive but can miss changes that preserve size and modification time.
A failed scan leaves the previous snapshot intact. Refreshes hold a SQLite write
transaction while scanning, so other writers may wait.

The index contains local project paths and file metadata. It does not store
source contents. The database uses the operating system's file permissions.
