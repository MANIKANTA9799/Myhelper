# Local workspace

The React workspace connects to the Python companion on your computer. Register
a project, refresh its index, configure a model and start a conversation.
The companion keeps project metadata and chat history in a local SQLite database.

## Development

Install Python 3.10 or newer and Node.js 22.12 or newer. From the repository root
in PowerShell, set up the companion.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e "./apps/companion[dev]"
python -m myhelper_companion
```

Keep this terminal open. Copy the API token printed at startup. In a second
terminal, from the repository root, start the web interface.

```powershell
cd apps/web
npm.cmd ci
npm.cmd run dev
```

Open the local address printed by Vite, normally http://127.0.0.1:5173, and
enter the token. Vite forwards API requests to the companion on port 8765.
The token is held in browser memory and must be entered again after a reload.

## Run the built workspace

From `apps/web`, run `npm.cmd run build`. From the repository root, with the
Python environment active, run the following command.

```powershell
python -m myhelper_companion --web-dir apps/web/dist
```

Open http://127.0.0.1:8765 and enter the printed token. This mode serves the
interface and API from the same local address. Use `--database PATH` to choose
a different SQLite file. The default database lives in the application data
directory.

## Use the workspace

1. Add an absolute project directory and refresh its index.
2. Open model settings and enter the name of an installed Ollama model. Keep
   the Ollama address on loopback. Configure Ollama itself for local-only use
   when privacy is required.
3. Create a conversation and ask a question. Repository context is selected
   from indexed files using terms from the question. The answer includes
   references to the source windows selected for that request.
4. Refresh the index after changing files. Deleted files are removed on a
   successful refresh.

For OpenAI, choose the provider and model, enable external requests, and store
the key in the OS credential store. Each request presents the prepared messages
for review and requires consent before sending. These messages can include
repository content and conversation history. The provider receives the messages
after consent.

## Data and limitations

Conversation messages and source references are stored locally in SQLite.
The database is not encrypted by MyHelper. Draft message payloads are held in
server memory, expire after ten minutes and may be evicted when the draft
limit is reached. Restarting the companion invalidates pending drafts. Prepare
a new request if a draft expires. Use one companion process for a database.

Answers currently arrive as a complete response. Source references identify
the context provided to the model and do not verify every claim in its answer.
For provider configuration and privacy details, see [LLM providers](LLM.md).
