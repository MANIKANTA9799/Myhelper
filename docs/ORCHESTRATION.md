# Task orchestration

Phase 4 introduces a durable, sequential task runner. The first plan collects
repository inventory and selects source locations for a request. Both agents
read existing project information. They do not edit files, run commands or
call a model.

## Lifecycle

1. Register and index a project using the workspace or companion API.
2. Create a run with a request. The planner creates two ordered tasks.
3. Execute one step or the full run. A worker claims each task in a SQLite
   transaction and renews its lease with a heartbeat while the agent runs.
4. Successful results and lifecycle events are persisted. A later task receives
   the results of preceding tasks through its agent context.
5. A failed task needs an explicit retry. An expired lease can be recovered
   into the interrupted state, then explicitly retried.

The lease token fences old workers. A worker whose lease expired cannot save a
result. Recovery never automatically repeats work. Successful tasks remain
available when a later task is retried.

## API

Start the companion as described in the [API guide](API.md). Use the bearer
token from its terminal. Replace the project ID with an indexed project ID.

```powershell
$token = Read-Host "API token"
$headers = @{ Authorization = "Bearer $token" }
$base = "http://127.0.0.1:8765"
$projectId = 1
$run = Invoke-RestMethod -Method Post -Uri "$base/projects/$projectId/runs" -Headers $headers -ContentType "application/json" -Body (@{ request = "Explain repository indexing" } | ConvertTo-Json)
$runId = $run.id
Invoke-RestMethod -Method Post -Uri "$base/projects/$projectId/runs/$runId/execute" -Headers $headers
Invoke-RestMethod -Uri "$base/projects/$projectId/runs/$runId" -Headers $headers
```

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/projects/{id}/runs` | List recent runs |
| POST | `/projects/{id}/runs` | Create a plan with `request` |
| GET | `/projects/{id}/runs/{run_id}` | Read tasks and events |
| POST | `/projects/{id}/runs/{run_id}/step` | Execute one task |
| POST | `/projects/{id}/runs/{run_id}/execute` | Execute remaining tasks sequentially |
| POST | `/projects/{id}/runs/{run_id}/recover` | Mark expired leases interrupted |
| POST | `/projects/{id}/runs/{run_id}/retry` | Requeue the failed or interrupted task |

The execute and step requests wait for their work to finish. They also check
for expired leases before claiming work. After a process crash, inspect the
run and call recover when the lease has expired. Retry only after reviewing
the state. A disconnected client can inspect the run before deciding what to do.
Built workspace mode adds the `/api` prefix to these paths.

## Boundaries

The request, results and events are stored in the local unencrypted SQLite
database. Built-in results contain file counts and source locations. Source
text is read during context selection and is not copied into task results.
Agent errors are recorded by exception type without their message.

This initial runner supports one task at a time per run. Separate runs can be
executed concurrently. Agents are trusted in-process Python code. The interface
does not sandbox agents or authorize future write operations. A hung agent
can continue running after lease loss, but its result is fenced. Add isolated
execution and approval controls before introducing agents with side effects.
