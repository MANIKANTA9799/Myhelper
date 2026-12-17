# ADR-007 Context selection and budget

## Status

Accepted for the initial implementation.

## Decision

Select source windows around explicit search terms. Rank files by lexical
matches and include paths and line ranges as evidence. Bound the serialized
context by a configurable character budget.

## Consequences

The budget is deterministic and independent of a model provider. It does not
predict token usage precisely. Lexical matching can miss relevant code that
uses different names. Provider specific token limits and semantic retrieval
can be added when needed.
