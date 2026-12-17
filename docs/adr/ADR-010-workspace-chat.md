# ADR-010 Local workspace and repository chat

## Status

Accepted.

## Decision

Use a React and TypeScript workspace backed by the local FastAPI companion.
During development, Vite proxies API requests to the companion. The companion
can serve the built interface and API from one loopback origin.

Store project-scoped conversations, messages and source references in SQLite.
Prepare a bounded request using the existing context builder and recent
conversation history. Show the prepared messages for cloud requests and require
per-request consent. Keep draft payloads in bounded server memory and persist
only draft metadata. Guard sends with conversation revisions, a provider
settings snapshot and a single claimed send per conversation.

## Consequences

The browser holds the local API token in memory. Conversation content persists
in the unencrypted local database. Pending drafts become invalid after a
restart or eviction. A completed draft can be requested again without making
another provider call. Failed or interrupted calls are never automatically
retried because the provider may already have received the request.

Source references describe the context supplied to the model. The interface
currently waits for a complete response. Multiple companion processes sharing
one database are outside the supported deployment.
