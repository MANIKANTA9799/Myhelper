# Engineering specialists

Testing requests ask for a scenario and observable expected result. Testing and
review outputs are checked for placeholders and potentially unrelated citations.
Warnings pause the workflow for human review. Rejecting a warning includes its
guidance in the next prepared request. These heuristics cannot establish that
an AI finding is correct.

The engineering workflow coordinates five model-backed specialists in order.
Research gathers findings, planning produces steps, coding proposes a patch,
testing designs cases and optional test changes, and review examines the
proposals. Each role returns a validated JSON artifact.

## Run a workflow

Register and index a project and configure a provider first. Use the local
bearer token as described in the [API guide](API.md).

~~~powershell
$token = Read-Host "API token"
$headers = @{ Authorization = "Bearer $token" }
$base = "http://127.0.0.1:8765"
$projectId = 1
$runs = "$base/projects/$projectId/runs"
$run = Invoke-RestMethod -Method Post -Uri $runs -Headers $headers -ContentType "application/json" -Body (@{ request = "Improve Widget"; workflow = "engineering" } | ConvertTo-Json)
$runUri = "$runs/$($run.id)"
$draft = Invoke-RestMethod -Method Post -Uri "$runUri/specialists/prepare" -Headers $headers -ContentType "application/json" -Body "{}"
$draft.messages | Format-List
~~~

Inspect the prepared messages and provider. To send a local request, use the
following command. Repeat preparation and sending for each next role.

~~~powershell
$run = Invoke-RestMethod -Method Post -Uri "$runUri/specialists/send" -Headers $headers -ContentType "application/json" -Body (@{ draft_id = $draft.id } | ConvertTo-Json)
$run.tasks
$run.reviews
~~~

For OpenAI, external requests must be enabled in provider settings. After
reviewing the exact prepared messages, send with `allow_external = $true` in
the body. Each draft needs its own consent. The request can include source
text and earlier artifacts.

Patch proposals and uncertain outputs pause the run. Inspect the artifact in
`reviews`, then submit a decision.

~~~powershell
$reviewId = $run.reviews[-1].id
$run = Invoke-RestMethod -Method Post -Uri "$runUri/reviews/$reviewId" -Headers $headers -ContentType "application/json" -Body (@{ approve = $true } | ConvertTo-Json)
~~~

Rejecting a proposal fails that task. Use the existing retry endpoint to
requeue it after reviewing the result. Failed model calls and invalid outputs
also require an explicit retry.

The dashboard shows validation errors beside the failed task. Expand **Failure
history** to inspect earlier attempts. Retry requeues the same task and includes
its diagnostic in the next prepared request. Review and send that request to
run the task again. Raw invalid model responses are not stored in the history.

Ollama specialist requests include the output JSON schema. OpenAI specialist
requests use JSON mode and validate the result locally. A model can still produce
invalid output, so retries remain subject to review.

Runs, tasks, results and failure history share the local SQLite database. On
Windows the default location is `%LOCALAPPDATA%\MyHelper\index.sqlite3`.
Each new run gets its own ID and tasks in that database. Retry keeps the run ID
and increments the task attempt when it starts. A custom `--database` path
overrides the default. Prepared drafts are held in memory and expire on restart.

## Endpoints

Create a run with `workflow: "engineering"` and optional
`min_context_length`. The default workflow remains `repository_brief`.

| Method | Path below `/projects/{id}/runs/{run_id}` | Purpose |
| --- | --- | --- |
| POST | `/specialists/prepare` | Prepare the next role, optionally with `terms` |
| POST | `/specialists/send` | Send `draft_id` with optional `allow_external` |
| DELETE | `/specialists/drafts/{draft_id}` | Discard a draft |
| POST | `/reviews/{review_id}` | Approve or reject with `approve` |

Built workspace mode adds the `/api` prefix. Drafts live in server memory for
up to ten minutes and are invalidated by a restart or eviction. Provider
configuration changes invalidate a draft. The ordinary step and execute routes
cannot run engineering tasks without preparation and consent.

## Validation and boundaries

All roles use the configured provider and require text generation. An optional
minimum context length must be verified from provider metadata. Unknown or
insufficient capacity fails the task. OpenAI currently reports unknown
capabilities, so a minimum requirement cannot be satisfied with that adapter.
The minimum describes advertised capacity and does not measure prompt tokens.

Source references must fit supplied source windows. Patches are validated
against those windows for existing files. New file paths are checked against
the current discovery policy. The supported diff subset excludes deletions,
renames, Git headers and newline markers. Proposals are never applied.
Testing produces plans and optional patch proposals. It does not run tests.
Coding may return a null patch with a reason for investigation-only work.
For existing files it can propose replacements using inclusive numbered source
ranges. MyHelper reads the original lines and builds the diff for review.
If the model supplies old lines, they must match the source exactly.
To check a local Ollama model with synthetic source, run
`python scripts/check_coding_ollama.py --model llama3.1:latest` from the root.
Recognized diff fences and matching Git headers are removed before source
validation. Patch contents still require the same checks and review.

Artifacts and review history are stored in local SQLite. Validation checks
structure and source locations, and cannot establish the correctness of a
model's claims. Source can change after preparation. Review proposals against
the current working tree before any future application.
