from pathlib import Path
import re
import secrets
import sqlite3
from typing import Annotated, Any, Callable, Literal, TypeVar

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool

from myhelper_companion.llm.config import ProviderName, ProviderSettings, ProviderSettingsStore
from myhelper_companion.execution import ExecutionConflict, ExecutionService
from myhelper_companion.execution.service import ExecutionError, ExecutionNotFound
from myhelper_companion.llm.credentials import CredentialStoreError
from myhelper_companion.conversations import (
    Conversation, ConversationNotFound, ConversationService, ConversationSummary, DraftConflict, DraftPreview,
)
from myhelper_companion.llm.manager import ProviderConfigChanged, ProviderManager
from myhelper_companion.memory import Evidence, MemoryConflict
from myhelper_companion.memory.service import MemoryNotFound
from myhelper_companion.llm.providers import (
    ChatMessage, ChatRequest, ChatResponse, CloudConsentRequired, CredentialMissing,
    ModelCapabilities, ProviderError, ProviderNotConfigured, Role,
)
from myhelper_companion.orchestration import Orchestrator
from myhelper_companion.orchestration.service import RunConflict, RunNotFound
from myhelper_companion.repository.context import RepositoryContextBuilder
from myhelper_companion.repository.indexer import (
    IndexResult, ProjectRootChangedError, RegisteredProject, RepositoryIndexer,
)
from myhelper_companion.repository.overview import project_overview
from myhelper_companion.repository.scanner import ScanError
from myhelper_companion.repository.search import (
    ProjectNotIndexedError, RepositorySearcher, SearchMode, SearchResult,
)
from myhelper_companion.storage.database import DatabaseVersionError

T = TypeVar("T")


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RegisterRequest(RequestModel):
    root: str = Field(min_length=1, max_length=32767)


class SearchRequest(RequestModel):
    query: str = Field(min_length=1, max_length=512)
    mode: SearchMode = "both"
    case_sensitive: bool = False
    limit: int = Field(default=50, ge=1, le=1000)
    excerpt_chars: int = Field(default=240, ge=1, le=2000)


Term = Annotated[str, Field(min_length=1, max_length=512)]


class ContextRequest(RequestModel):
    terms: list[Term] = Field(min_length=1, max_length=16)
    budget_chars: int = Field(default=12_000, ge=14, le=100_000)
    surrounding_lines: int = Field(default=8, ge=0, le=50)
    max_files: int = Field(default=8, ge=1, le=50)
    max_snippets_per_file: int = Field(default=4, ge=1, le=20)
    max_snippet_chars: int = Field(default=2400, ge=1, le=100_000)
    case_sensitive: bool = False


class ProjectResponse(BaseModel):
    id: int
    root: str
    indexed_at_ns: str | None
    file_count: int

    @classmethod
    def from_project(cls, project: RegisteredProject) -> "ProjectResponse":
        return cls(id=project.id, root=project.root, file_count=project.file_count,
                   indexed_at_ns=str(project.indexed_at_ns) if project.indexed_at_ns is not None else None)


class IndexResponse(BaseModel):
    root: str
    added: int
    updated: int
    unchanged: int
    removed: int
    indexed_at_ns: str

    @classmethod
    def from_result(cls, result: IndexResult) -> "IndexResponse":
        return cls(root=result.root, added=result.added, updated=result.updated,
                   unchanged=result.unchanged, removed=result.removed,
                   indexed_at_ns=str(result.indexed_at_ns))


class ContextResponse(BaseModel):
    context: str
    budget_chars: int
    used_chars: int
    truncated: bool
    skipped_files: int


class ProviderConfigRequest(RequestModel):
    provider: ProviderName
    model: str = Field(min_length=1, max_length=200)
    local_url: str = Field(default="http://127.0.0.1:11434", max_length=256)
    external_network_enabled: StrictBool = False


class CredentialRequest(RequestModel):
    api_key: SecretStr = Field(min_length=1, max_length=4096)


class ConsentRequest(RequestModel):
    allow_external: StrictBool = False


class MessageRequest(RequestModel):
    role: Role
    content: str = Field(min_length=1, max_length=200_000)


class ChatApiRequest(ConsentRequest):
    messages: list[MessageRequest] = Field(min_length=1, max_length=64)
    max_output_tokens: int = Field(default=1024, ge=1, le=32768)


class PrepareConversationRequest(RequestModel):
    message: str = Field(min_length=1, max_length=16_000)
    use_context: bool = True
    terms: list[Term] | None = Field(default=None, min_length=1, max_length=16)
    budget_chars: int = Field(default=12_000, ge=14, le=50_000)


class SendDraftRequest(ConsentRequest):
    draft_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class CreateRunRequest(RequestModel):
    request: str = Field(min_length=1, max_length=4000)
    workflow: Literal["repository_brief", "engineering"] = "repository_brief"
    min_context_length: int | None = Field(default=None, ge=1, le=10_000_000)


class PrepareSpecialistRequest(RequestModel):
    terms: list[Term] | None = Field(default=None, min_length=1, max_length=16)


class SpecialistSendRequest(ConsentRequest):
    draft_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class ArtifactReviewRequest(RequestModel):
    approve: StrictBool


class ExecutionCreateRequest(RequestModel):
    run_id: int = Field(ge=1)
    approve: StrictBool


class ExecutionApproval(RequestModel):
    approve: StrictBool
    approval_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


class ExecutionTestRequest(RequestModel):
    template: Literal["pytest", "unittest"]
    approve: StrictBool


class ExecutionCleanupRequest(RequestModel):
    approve_discard: StrictBool


class ExecutionRecoveryRequest(RequestModel):
    confirm_stopped: StrictBool


class EvidenceRequest(RequestModel):
    path: str = Field(min_length=1, max_length=1024)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)


class FingerprintedEvidence(EvidenceRequest):
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class MemoryProposalRequest(RequestModel):
    agent: str
    idempotency_key: str
    key: str
    value: str = Field(min_length=1, max_length=4000)
    evidence: list[FingerprintedEvidence] = Field(min_length=1, max_length=8)
    base_version: int = Field(ge=0)


class MemoryReviewRequest(RequestModel):
    approve: StrictBool
    expected_version: int = Field(ge=0)


class PrivateMemoryRequest(RequestModel):
    value: Any
    expected_version: int = Field(ge=0)


def _run(function: Callable[..., T], *args, **kwargs) -> T:
    try:
        return function(*args, **kwargs)
    except ProjectNotIndexedError as error:
        raise HTTPException(409, "Project must be indexed first") from error
    except RunNotFound as error:
        raise HTTPException(404, "Project or task run not found") from error
    except ExecutionNotFound as error:
        raise HTTPException(404, "Project or execution workspace not found") from error
    except ExecutionConflict as error:
        raise HTTPException(409, str(error)) from error
    except ExecutionError as error:
        raise HTTPException(503, str(error)) from error
    except MemoryNotFound as error:
        raise HTTPException(404, "Project or memory not found") from error
    except MemoryConflict as error:
        raise HTTPException(409, str(error)) from error
    except ConversationNotFound as error:
        raise HTTPException(404, "Conversation or draft not found") from error
    except RunConflict as error:
        raise HTTPException(409, str(error)) from error
    except (DraftConflict, ProviderConfigChanged) as error:
        raise HTTPException(409, "Conversation, draft or provider configuration changed") from error
    except ProjectRootChangedError as error:
        raise HTTPException(409, "Registered project root has changed") from error
    except CloudConsentRequired as error:
        raise HTTPException(403, "Provider access is blocked by privacy settings") from error
    except (ProviderNotConfigured, CredentialMissing) as error:
        raise HTTPException(409, "Provider or credential is not configured") from error
    except CredentialStoreError as error:
        raise HTTPException(503, "OS credential store is unavailable") from error
    except ProviderError as error:
        raise HTTPException(502, "Configured provider could not complete the request") from error
    except (ScanError, OSError) as error:
        raise HTTPException(409, "Project files could not be inspected safely") from error
    except ValueError as error:
        raise HTTPException(422, "Invalid request parameters") from error
    except (sqlite3.Error, DatabaseVersionError) as error:
        raise HTTPException(503, "Local index is unavailable") from error


def create_app(
    *, token: str, index: RepositoryIndexer | None = None, providers: ProviderManager | None = None,
    orchestrator: Orchestrator | None = None,
) -> FastAPI:
    if not re.fullmatch(r"[A-Za-z0-9._~-]{32,256}", token):
        raise ValueError("API token must contain 32 to 256 URL-safe characters")
    index = index if index is not None else RepositoryIndexer()
    searcher = RepositorySearcher(index)
    builder = RepositoryContextBuilder(index)
    providers = providers if providers is not None else ProviderManager(ProviderSettingsStore(index.database))
    conversations = ConversationService(index, providers)
    orchestrator = orchestrator if orchestrator is not None else Orchestrator(index, providers=providers)
    execution = ExecutionService(index)
    bearer = HTTPBearer(auto_error=False)

    def require_token(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> None:
        if (credentials is None or credentials.scheme.lower() != "bearer"
                or not secrets.compare_digest(credentials.credentials.encode(), token.encode())):
            raise HTTPException(401, "Valid bearer token required", headers={"WWW-Authenticate": "Bearer"})

    app = FastAPI(
        title="MyHelper Local Companion", version="0.1.0",
        docs_url=None, redoc_url=None, openapi_url=None,
        dependencies=[Depends(require_token)],
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError):
        if request.url.path.endswith("/llm/credentials/openai"):
            return JSONResponse(status_code=422, content={"detail": "Invalid credential request"})
        return await request_validation_exception_handler(request, error)

    def project_root(project_id: int) -> Path:
        project = _run(index.get_registered, project_id)
        if project is None:
            raise HTTPException(404, "Project not found")
        return Path(project.root)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/openapi.json", include_in_schema=False)
    def openapi() -> dict:
        return app.openapi()

    @app.post("/projects", status_code=201)
    def register(request: RegisterRequest) -> ProjectResponse:
        return ProjectResponse.from_project(_run(index.register, Path(request.root)))

    @app.get("/projects")
    def projects(
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[ProjectResponse]:
        return [ProjectResponse.from_project(p) for p in _run(index.list_registered, limit=limit, offset=offset)]

    @app.get("/projects/{project_id}")
    def project(project_id: int) -> ProjectResponse:
        registered = _run(index.get_registered, project_id)
        if registered is None:
            raise HTTPException(404, "Project not found")
        return ProjectResponse.from_project(registered)

    @app.get("/projects/{project_id}/overview")
    def overview(project_id: int) -> dict:
        result = _run(project_overview, index, project_id)
        if result is None:
            raise HTTPException(404, "Project not found")
        return result

    @app.post("/projects/{project_id}/index")
    def refresh(project_id: int) -> IndexResponse:
        root = project_root(project_id)
        return IndexResponse.from_result(_run(index.refresh, root, expected_root=root))

    @app.post("/projects/{project_id}/search")
    def search(project_id: int, request: SearchRequest) -> SearchResult:
        root = project_root(project_id)
        return _run(searcher.search, root, **request.model_dump(), expected_root=root)

    @app.post("/projects/{project_id}/context")
    def context(project_id: int, request: ContextRequest) -> ContextResponse:
        root = project_root(project_id)
        bundle = _run(builder.build, root, **request.model_dump(), expected_root=root)
        return ContextResponse(context=bundle.render(), budget_chars=bundle.budget_chars,
                               used_chars=bundle.used_chars, truncated=bundle.truncated,
                               skipped_files=bundle.skipped_files)

    @app.get("/llm/config")
    def provider_config() -> ProviderSettings | None:
        return _run(providers.settings.get)

    @app.put("/llm/config")
    def configure_provider(request: ProviderConfigRequest) -> ProviderSettings:
        settings = _run(ProviderSettings, **request.model_dump())
        _run(providers.configure, settings)
        return settings

    @app.put("/llm/credentials/openai", status_code=204, response_class=Response)
    def set_openai_credential(request: CredentialRequest) -> Response:
        _run(providers.credentials.set, request.api_key.get_secret_value())
        return Response(status_code=204)

    @app.delete("/llm/credentials/openai", status_code=204, response_class=Response)
    def delete_openai_credential() -> Response:
        _run(providers.credentials.delete)
        return Response(status_code=204)

    @app.post("/llm/capabilities")
    def capabilities(request: ConsentRequest) -> ModelCapabilities:
        return _run(providers.capabilities, allow_external=request.allow_external)

    @app.post("/llm/chat")
    def model_chat(request: ChatApiRequest) -> ChatResponse:
        messages = tuple(ChatMessage(m.role, m.content) for m in request.messages)
        chat = _run(ChatRequest, messages, request.max_output_tokens)
        return _run(providers.chat, chat, allow_external=request.allow_external)

    @app.get("/projects/{project_id}/conversations")
    def list_conversations(project_id: int) -> list[ConversationSummary]:
        return _run(conversations.list_conversations, project_id)

    @app.post("/projects/{project_id}/conversations", status_code=201)
    def create_conversation(project_id: int) -> Conversation:
        return _run(conversations.create, project_id)

    @app.get("/projects/{project_id}/conversations/{conversation_id}")
    def get_conversation(project_id: int, conversation_id: int) -> Conversation:
        return _run(conversations.get, project_id, conversation_id)

    @app.delete("/projects/{project_id}/conversations/{conversation_id}", status_code=204, response_class=Response)
    def delete_conversation(project_id: int, conversation_id: int) -> Response:
        _run(conversations.delete, project_id, conversation_id)
        return Response(status_code=204)

    @app.post("/projects/{project_id}/conversations/{conversation_id}/prepare")
    def prepare_conversation(
        project_id: int, conversation_id: int, request: PrepareConversationRequest
    ) -> DraftPreview:
        return _run(conversations.prepare, project_id, conversation_id, **request.model_dump())

    @app.post("/projects/{project_id}/conversations/{conversation_id}/send")
    def send_conversation(project_id: int, conversation_id: int, request: SendDraftRequest) -> Conversation:
        return _run(conversations.send, project_id, conversation_id, request.draft_id,
                    allow_external=request.allow_external)

    @app.delete("/projects/{project_id}/conversations/{conversation_id}/drafts/{draft_id}", status_code=204, response_class=Response)
    def discard_draft(project_id: int, conversation_id: int, draft_id: str) -> Response:
        _run(conversations.discard, project_id, conversation_id, draft_id)
        return Response(status_code=204)

    @app.get("/projects/{project_id}/runs")
    def list_runs(project_id: int) -> list[dict]:
        return _run(orchestrator.list_runs, project_id)

    @app.post("/projects/{project_id}/runs", status_code=201)
    def create_run(project_id: int, request: CreateRunRequest) -> dict:
        return _run(orchestrator.create, project_id, **request.model_dump())

    @app.get("/projects/{project_id}/runs/{run_id}")
    def get_run(project_id: int, run_id: int) -> dict:
        return _run(orchestrator.get, project_id, run_id)

    @app.post("/projects/{project_id}/runs/{run_id}/step")
    def step_run(project_id: int, run_id: int) -> dict:
        return _run(orchestrator.step, project_id, run_id)

    @app.post("/projects/{project_id}/runs/{run_id}/execute")
    def execute_run(project_id: int, run_id: int) -> dict:
        return _run(orchestrator.execute, project_id, run_id)

    @app.post("/projects/{project_id}/runs/{run_id}/recover")
    def recover_run(project_id: int, run_id: int) -> dict:
        return _run(orchestrator.recover, project_id, run_id)

    @app.post("/projects/{project_id}/runs/{run_id}/retry")
    def retry_run(project_id: int, run_id: int) -> dict:
        return _run(orchestrator.retry, project_id, run_id)

    @app.post("/projects/{project_id}/runs/{run_id}/specialists/prepare")
    def prepare_specialist(project_id: int, run_id: int, request: PrepareSpecialistRequest) -> dict:
        return _run(orchestrator.specialists.prepare, project_id, run_id, **request.model_dump())

    @app.post("/projects/{project_id}/runs/{run_id}/specialists/send")
    def send_specialist(project_id: int, run_id: int, request: SpecialistSendRequest) -> dict:
        return _run(orchestrator.specialists.send, project_id, run_id, **request.model_dump())

    @app.delete("/projects/{project_id}/runs/{run_id}/specialists/drafts/{draft_id}", status_code=204,
                response_class=Response)
    def discard_specialist(project_id: int, run_id: int, draft_id: str) -> Response:
        _run(orchestrator.specialists.discard, project_id, run_id, draft_id)
        return Response(status_code=204)

    @app.post("/projects/{project_id}/runs/{run_id}/reviews/{review_id}")
    def review_artifact(project_id: int, run_id: int, review_id: int, request: ArtifactReviewRequest) -> dict:
        return _run(orchestrator.review, project_id, run_id, review_id, **request.model_dump())

    @app.get("/projects/{project_id}/executions")
    def list_executions(project_id: int) -> list[dict]:
        return _run(execution.list_workspaces, project_id)

    @app.post("/projects/{project_id}/executions", status_code=201)
    def create_execution(project_id: int, request: ExecutionCreateRequest) -> dict:
        return _run(execution.create, project_id, **request.model_dump())

    @app.get("/projects/{project_id}/executions/{workspace_id}")
    def get_execution(project_id: int, workspace_id: str) -> dict:
        return _run(execution.get, project_id, workspace_id)

    @app.get("/projects/{project_id}/executions/{workspace_id}/preview")
    def preview_execution(project_id: int, workspace_id: str) -> dict:
        return _run(execution.preview, project_id, workspace_id)

    @app.get("/projects/{project_id}/executions/{workspace_id}/changes")
    def execution_changes(project_id: int, workspace_id: str) -> dict:
        return _run(execution.changes, project_id, workspace_id)

    @app.post("/projects/{project_id}/executions/{workspace_id}/test")
    def test_execution(project_id: int, workspace_id: str, request: ExecutionTestRequest) -> dict:
        return _run(execution.test, project_id, workspace_id, **request.model_dump())

    @app.post("/projects/{project_id}/executions/{workspace_id}/integrate")
    def integrate_execution(project_id: int, workspace_id: str, request: ExecutionApproval) -> dict:
        return _run(execution.integrate, project_id, workspace_id, **request.model_dump())

    @app.post("/projects/{project_id}/executions/{workspace_id}/rollback")
    def rollback_execution(project_id: int, workspace_id: str, request: ExecutionApproval) -> dict:
        return _run(execution.rollback, project_id, workspace_id, **request.model_dump())

    @app.post("/projects/{project_id}/executions/{workspace_id}/cleanup")
    def cleanup_execution(project_id: int, workspace_id: str, request: ExecutionCleanupRequest) -> dict:
        return _run(execution.cleanup, project_id, workspace_id, **request.model_dump())

    @app.post("/projects/{project_id}/executions/{workspace_id}/recover")
    def recover_execution(project_id: int, workspace_id: str, request: ExecutionRecoveryRequest) -> dict:
        return _run(execution.recover, project_id, workspace_id, **request.model_dump())

    memory = orchestrator.memory

    @app.post("/projects/{project_id}/memory/evidence")
    def capture_evidence(project_id: int, request: EvidenceRequest) -> Evidence:
        return _run(memory.evidence.capture, project_id, **request.model_dump())

    @app.get("/projects/{project_id}/memory/private/{agent}/{key}")
    def private_memory(project_id: int, agent: str, key: str) -> dict | None:
        return _run(memory.private_get, project_id, agent, key)

    @app.put("/projects/{project_id}/memory/private/{agent}/{key}")
    def put_private_memory(project_id: int, agent: str, key: str, request: PrivateMemoryRequest) -> dict:
        return _run(memory.private_put, project_id, agent, key, **request.model_dump())

    @app.get("/projects/{project_id}/memory/proposals")
    def memory_proposals(project_id: int) -> list[dict]:
        return _run(memory.list_proposals, project_id)

    @app.post("/projects/{project_id}/memory/proposals", status_code=201)
    def propose_memory(project_id: int, request: MemoryProposalRequest) -> dict:
        evidence = tuple(_run(Evidence, **item.model_dump()) for item in request.evidence)
        return _run(memory.propose, project_id, request.agent, request.idempotency_key,
                    request.key, request.value, evidence, request.base_version)

    @app.post("/projects/{project_id}/memory/proposals/{proposal_id}/review")
    def review_memory(project_id: int, proposal_id: int, request: MemoryReviewRequest) -> dict:
        return _run(memory.review, project_id, proposal_id, **request.model_dump())

    @app.get("/projects/{project_id}/memory/events")
    def memory_events(project_id: int) -> list[dict]:
        return _run(memory.events, project_id)

    @app.get("/projects/{project_id}/memory/shared")
    def shared_memory_keys(project_id: int) -> list[dict]:
        return _run(memory.shared_keys, project_id)

    @app.get("/projects/{project_id}/memory/shared/{key}")
    def shared_memory(project_id: int, key: str) -> dict | None:
        return _run(memory.get_shared, project_id, key)

    @app.get("/projects/{project_id}/memory/shared/{key}/history")
    def shared_memory_history(project_id: int, key: str) -> list[dict]:
        return _run(memory.history, project_id, key)

    return app
