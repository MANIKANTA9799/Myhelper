# ADR-002: Progressive repository intelligence

- Status: Accepted direction
- Decision: Start with lightweight discovery and on-demand filename/content search. Perform deeper analysis only when needed.
- Context: Full indexing up front adds complexity and cost before use cases justify it.
- Consequences: Retrieval is task-driven. Cache freshness must be checked before trusting stored findings. AST/import analysis is deferred.
