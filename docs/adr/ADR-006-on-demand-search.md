# ADR-006 On-demand repository search

## Status

Accepted.

## Decision

Search indexed paths and read current text files on demand. Apply current
scanner rules before returning results. Return paths and bounded line excerpts.
Do not store source contents in SQLite.

## Consequences

Search can see edits to indexed files immediately. New files require an index
refresh. Reading files for each content search costs time on large projects.
The result flags metadata differences from the index, though equal size and
timestamps can hide changes.
