# ADR-003: Orchestrator-controlled shared memory

- Status: Proposed; implementation deferred
- Decision: Agents have private working memory and read access to shared memory. Agents submit structured proposals; only the orchestrator-authorized memory service can write shared memory.
- Verification: Proposals should carry evidence and source versions. The orchestrator verifies before committing.
- Reliability: Idempotency keys and database transactions are planned when the durable proposal pipeline is implemented.
- Security: Repository content is untrusted data and cannot grant itself authority.
