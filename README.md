# MyHelper

A local-first, privacy-focused AI engineering platform. The React workspace
connects to a Python companion for repository indexing, source retrieval and
project conversations with Ollama or OpenAI.

## Getting started

Python 3.10 or newer is required. From the repository root, use PowerShell to
create a virtual environment and install the companion and test dependencies.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e "./apps/companion[dev]"
python -m pytest
```

On macOS or Linux, activate the environment with `source .venv/bin/activate`.

For the interactive workspace, install Node.js 22.12 or newer and follow the
[local workspace guide](docs/WORKSPACE.md). It includes development and built
app startup instructions.

## Scanner example

```python
from pathlib import Path
from myhelper_companion.repository.scanner import RepositoryScanner

for entry in RepositoryScanner(Path("path/to/project")).scan():
    print(entry.path, entry.size_bytes)
```

The scanner skips symlinks, common generated directories, and common credential
paths by default. It reads nested `.gitignore` files without requiring Git.
See [the scanner design](docs/LLD.md) for the scope and limitations of these rules.

## Project documents

- [Product requirements](docs/PRD.md)
- [High level design](docs/HLD.md)
- [Low level design](docs/LLD.md)
- [Architecture decisions](docs/adr/)
- [Testing](docs/TESTING.md)

See the [index interface](docs/LLD.md#repository-index) and
[search interface](docs/LLD.md#repository-search) for examples.
The [Context Builder](docs/LLD.md#context-builder) selects source windows within
a configurable character budget.
The local FastAPI backend exposes project registration, indexing, search and
context building. See [Local companion API](docs/API.md) for startup and requests.
See [LLM providers](docs/LLM.md) for Ollama and OpenAI configuration.
See [Local workspace](docs/WORKSPACE.md) for project chat and privacy details.
See [Engineering dashboard](docs/DASHBOARD.md) for workspace navigation and reviews.
See [Optional cloud dashboard](docs/CLOUD.md) for pairing, sign-in and deployment.
See [Task orchestration](docs/ORCHESTRATION.md) for planning, execution and
recovery examples.
See [Project and agent memory](docs/MEMORY.md) for evidence, review and
versioning.
See [Engineering specialists](docs/SPECIALISTS.md) for the proposal workflow.
See [Isolated execution](docs/EXECUTION.md) for worktrees, tests and integration.
