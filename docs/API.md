# Local companion API

## Start the server

From the repository root in PowerShell, install the companion and start it.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e "./apps/companion[dev]"
python -m myhelper_companion
```

The server listens on `127.0.0.1:8765`. Use `--port 9000` to select another
port. A random bearer token is printed once in the terminal at startup. Keep it
private. For a stable token, set `MYHELPER_API_TOKEN` before starting the server.
It must contain 32 to 256 URL safe characters. The configured token is not printed.

All endpoints require `Authorization: Bearer <token>`. The server checks the
Host header, disables access logs and does not enable cross origin requests.
The CLI binds only to loopback. Run it on a trusted computer and keep the token
out of source control. The API does not provide transport encryption or protect
against a process that already has access to the token.

## Try a request

In another PowerShell window, enter the token printed by the server.

```powershell
$token = Read-Host "API token"
$headers = @{ Authorization = "Bearer $token" }
$base = "http://127.0.0.1:8765"
$project = Invoke-RestMethod -Method Post -Uri "$base/projects" -Headers $headers -ContentType "application/json" -Body (@{root = "C:\Projects\Example"} | ConvertTo-Json)
$id = $project.id
Invoke-RestMethod -Method Post -Uri "$base/projects/$id/index" -Headers $headers
Invoke-RestMethod -Method Post -Uri "$base/projects/$id/search" -Headers $headers -ContentType "application/json" -Body (@{query = "RepositoryScanner"; mode = "both"} | ConvertTo-Json)
Invoke-RestMethod -Method Post -Uri "$base/projects/$id/context" -Headers $headers -ContentType "application/json" -Body (@{terms = @("RepositoryScanner"); budget_chars = 12000} | ConvertTo-Json)
```

Replace the example root with an absolute path to an existing directory.

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Check the server |
| GET | `/openapi.json` | Read the API schema |
| POST | `/projects` | Register an absolute project root |
| GET | `/projects` | List projects with optional `limit` and `offset` |
| GET | `/projects/{id}` | Read project metadata |
| GET | `/projects/{id}/overview` | Summarize indexed directories and file types |
| POST | `/projects/{id}/index` | Refresh the local index |
| POST | `/projects/{id}/search` | Search filenames or current content |
| POST | `/projects/{id}/context` | Build a bounded context bundle |
| GET | `/projects/{id}/conversations` | List project conversations |
| POST | `/projects/{id}/conversations` | Create a conversation |
| GET | `/projects/{id}/conversations/{conversation_id}` | Read conversation history |
| DELETE | `/projects/{id}/conversations/{conversation_id}` | Delete a conversation |
| POST | `/projects/{id}/conversations/{conversation_id}/prepare` | Prepare a message and source context |
| POST | `/projects/{id}/conversations/{conversation_id}/send` | Send a prepared draft |
| DELETE | `/projects/{id}/conversations/{conversation_id}/drafts/{draft_id}` | Discard a pending draft |

Preparation accepts `message`, `use_context`, optional `terms` and
`budget_chars`. The response includes a draft ID and the prepared messages.
Sending accepts `draft_id` and `allow_external`. OpenAI requires enabled
external requests and explicit consent for the prepared draft. Drafts expire
after ten minutes and become invalid on companion restart.

When serving the built workspace with `--web-dir`, API paths have an
additional `/api` prefix. See [Local workspace](WORKSPACE.md).

Search accepts `query`, `mode`, `case_sensitive`, `limit` and
`excerpt_chars`. Context accepts `terms`, `budget_chars`, `surrounding_lines`,
`max_files`, `max_snippets_per_file`, `max_snippet_chars` and `case_sensitive`.
The context response contains the exact JSON text measured by `used_chars`.
Index timestamps in API responses are strings to preserve nanosecond precision.

An unknown project returns 404. A missing or changed root, an incomplete scan,
or searching before indexing returns 409. Invalid input returns 422 and an
unavailable index returns 503.
