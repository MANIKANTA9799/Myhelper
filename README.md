# MyHelper

A local-first, repository-aware AI development assistant.

## First milestone: Repository Scanner

Build a safe scanner that:
1. Validates a selected project directory.
2. Discovers files recursively.
3. Respects exclusions and `.gitignore`.
4. Returns project-relative paths and metadata.
5. Prevents symlinks from escaping the project root.
6. Handles large repositories without loading every result into memory.

## Structure

```text
apps/
  companion/
    pyproject.toml
    README.md
    src/myhelper_companion/
      __init__.py
      repository/
        __init__.py
        scanner.py
    tests/
      test_scanner.py
docs/
  PRD.md
  HLD.md
  LLD.md
  adr/
    ADR-001-local-first.md
    ADR-002-repository-intelligence.md
    ADR-003-agent-memory.md
```

## Start

```bash
cd apps/companion
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate
python -m pip install -e ".[dev]"
pytest
```

The scanner is intentionally unfinished. Your first task is to implement it while keeping the tests passing.
