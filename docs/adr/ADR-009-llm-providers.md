# ADR-009 Provider selection and privacy

## Status

Accepted.

## Decision

Use a provider interface with Ollama and OpenAI adapters. Store the active
provider and model in SQLite. Store OpenAI credentials in the OS credential
store through Keyring. Require both a saved network setting and consent on each
external request.

## Consequences

The local adapter accepts loopback endpoints and checks Ollama metadata for
remote models. The operator must configure Ollama itself for local only use.
MyHelper cannot verify the behavior of a separate runtime. Cloud requests go
to the OpenAI Responses API over HTTPS. Provider failures never select another
provider.

The HTTP client ignores proxy environment settings and rejects redirects.
Unknown model capabilities remain unknown until a reliable source is available.

## References

- [Ollama chat API](https://docs.ollama.com/api/chat)
- [Ollama model details](https://docs.ollama.com/api-reference/show-model-details)
- [OpenAI Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create)
- [Keyring security considerations](https://keyring.readthedocs.io/en/stable/#security-considerations)
