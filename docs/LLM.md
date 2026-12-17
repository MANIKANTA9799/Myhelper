# LLM providers

The companion supports Ollama and OpenAI. No provider is selected by default.
The user selects a model and can change it through the local API. There is no
automatic fallback.

## Configuration

Start the companion using the [API guide](API.md). The examples below use the
same $base and $headers variables from that guide.

For an installed Ollama model, configure the loopback endpoint.

~~~powershell
Invoke-RestMethod -Method Put -Uri "$base/llm/config" -Headers $headers -ContentType "application/json" -Body (@{
    provider = "ollama"
    model = "your-installed-model"
    local_url = "http://127.0.0.1:11434"
} | ConvertTo-Json)
~~~

Only HTTP loopback addresses are accepted for Ollama. The adapter checks model
metadata for remote models before sending messages and rejects cloud model
names. A local server can still forward requests independently. For local only
inference, disable cloud features on the Ollama server with
\`OLLAMA_NO_CLOUD=1\` and restart it. Verify that your model is installed locally.
See the [Ollama FAQ](https://docs.ollama.com/faq) for server configuration.

For OpenAI, store the key in the OS credential store through the authenticated
local API. The key is never stored in SQLite or returned by the API.

~~~powershell
$secureKey = Read-Host "OpenAI API key" -AsSecureString
$key = [System.Net.NetworkCredential]::new("", $secureKey).Password
Invoke-RestMethod -Method Put -Uri "$base/llm/credentials/openai" -Headers $headers -ContentType "application/json" -Body (@{api_key = $key} | ConvertTo-Json)
Remove-Variable key, secureKey
Invoke-RestMethod -Method Put -Uri "$base/llm/config" -Headers $headers -ContentType "application/json" -Body (@{
    provider = "openai"
    model = "your-openai-model"
    external_network_enabled = $true
} | ConvertTo-Json)
~~~

The OS store must use a supported Keyring backend. MyHelper rejects plaintext,
null and unrecognized backends. The key is briefly present in process memory
when supplied or used. Delete it with \`DELETE /llm/credentials/openai\`.

## Requests

Use \`POST /llm/chat\` with messages and an optional output token limit.

~~~powershell
Invoke-RestMethod -Method Post -Uri "$base/llm/chat" -Headers $headers -ContentType "application/json" -Body (@{
    messages = @(@{role = "user"; content = "Explain a database transaction."})
    max_output_tokens = 512
} | ConvertTo-Json -Depth 5)
~~~

For OpenAI, every request requires \`allow_external: true\` in addition to the
saved \`external_network_enabled\` setting. All supplied messages, including any
repository context, are sent to OpenAI. Review the content before consenting.
The adapter sets \`store: false\`; provider retention and other data handling
remain subject to the provider's policies.

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | \`/llm/config\` | Read the active configuration |
| PUT | \`/llm/config\` | Replace the active configuration |
| PUT | \`/llm/credentials/openai\` | Store an API key |
| DELETE | \`/llm/credentials/openai\` | Remove the stored key |
| POST | \`/llm/capabilities\` | Read model capability information |
| POST | \`/llm/chat\` | Run a text request |

The capabilities endpoint accepts \`{"allow_external": false}\`. Ollama
reports available metadata. OpenAI capabilities are unknown in this release.
An architecture context length may exceed the server's serving limit.
Tool execution, streaming and conversation persistence are deferred.

Requests return 403 when privacy settings block access, 409 when configuration
or credentials are missing, 502 for provider failures and 503 for credential
store failures. No provider switch occurs on failure.
