# MyHelper local companion

The companion currently provides repository discovery and file metadata.
It requires Python 3.10 or newer.

It also provides SQLite indexing, search, context selection and a local FastAPI
server. Start the server with `python -m myhelper_companion` after installation.
See [the API guide](../../docs/API.md) for authentication and example requests.
See [the workspace guide](../../docs/WORKSPACE.md) for the React interface and
the built workspace startup command.

From this directory, install dependencies and run its tests.

```powershell
python -m pip install -e ".[dev]"
python -m pytest
```

Run `python -m pytest` from the repository root to include both test suites.
The scanner contract and privacy limits are described in
[the low level design](../../docs/LLD.md).
