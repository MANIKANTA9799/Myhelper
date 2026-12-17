from dataclasses import dataclass
import re
from typing import Literal, Protocol

import httpx

from myhelper_companion.llm.config import ProviderSettings

Role = Literal["system", "user", "assistant"]


class ProviderError(RuntimeError):
    """A model request could not be completed."""


class ProviderUnavailable(ProviderError):
    pass


class ProviderProtocolError(ProviderError):
    pass


class CloudConsentRequired(ProviderError):
    pass


class ProviderNotConfigured(ProviderError):
    pass


class CredentialMissing(ProviderError):
    pass


@dataclass(frozen=True)
class ChatMessage:
    role: Role
    content: str

    def __post_init__(self) -> None:
        if self.role not in ("system", "user", "assistant") or not self.content:
            raise ValueError("Invalid chat message")


@dataclass(frozen=True)
class ChatRequest:
    messages: tuple[ChatMessage, ...]
    max_output_tokens: int = 1024
    response_schema: dict | None = None

    def __post_init__(self) -> None:
        if (not 1 <= len(self.messages) <= 64 or not 1 <= self.max_output_tokens <= 32768
                or sum(len(m.content) for m in self.messages) > 200_000):
            raise ValueError("Invalid chat request limits")


@dataclass(frozen=True)
class ChatResponse:
    provider: str
    model: str
    text: str
    status: str
    input_tokens: int | None
    output_tokens: int | None


@dataclass(frozen=True)
class ModelCapabilities:
    provider: str
    model: str
    context_length: int | None
    supports_tools: bool | None
    source: str


class ModelProvider(Protocol):
    def chat(self, request: ChatRequest) -> ChatResponse: ...
    def capabilities(self) -> ModelCapabilities: ...


def _count(value) -> int | None:
    return value if type(value) is int and value >= 0 else None


class JsonTransport:
    def __init__(self, transport: httpx.BaseTransport | None = None):
        self.transport = transport

    def post(self, url: str, payload: dict, *, api_key: str | None = None) -> dict:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        try:
            with httpx.Client(
                transport=self.transport, trust_env=False, follow_redirects=False,
                timeout=httpx.Timeout(120, connect=5),
            ) as client:
                response = client.post(url, json=payload, headers=headers)
            if not response.is_success:
                raise ProviderUnavailable(f"Provider returned HTTP {response.status_code}")
            data = response.json()
            if not isinstance(data, dict):
                raise ProviderProtocolError("Invalid provider response")
            return data
        except httpx.HTTPError:
            raise ProviderUnavailable("Could not reach the configured provider") from None
        except ValueError:
            raise ProviderProtocolError("Invalid provider response") from None


class OllamaProvider:
    def __init__(self, settings: ProviderSettings, transport: JsonTransport):
        self.settings = settings
        self.transport = transport

    def _show(self) -> dict:
        if re.search(r"(?:^|[:/\-])cloud(?:$|[:/\-])", self.settings.model, re.IGNORECASE):
            raise CloudConsentRequired("Cloud models cannot be used through the local provider")
        info = self.transport.post(self.settings.local_url + "/api/show", {"model": self.settings.model})
        if info.get("remote_model") or info.get("remote_host"):
            raise CloudConsentRequired("Remote Ollama models cannot be used through the local provider")
        return info

    def capabilities(self) -> ModelCapabilities:
        info = self._show()
        model_info = info.get("model_info")
        model_info = model_info if isinstance(model_info, dict) else {}
        architecture = model_info.get("general.architecture")
        length = _count(model_info.get(f"{architecture}.context_length")) if isinstance(architecture, str) else None
        if length is None:
            lengths = [_count(value) for key, value in model_info.items() if key.endswith(".context_length")]
            length = lengths[0] if len(lengths) == 1 else None
        serving_length = _count(info.get("serving_context_length"))
        source = "ollama_model_metadata"
        if serving_length:
            length, source = serving_length, "ollama_serving"
        capabilities = info.get("capabilities")
        tools = "tools" in capabilities if isinstance(capabilities, list) else None
        return ModelCapabilities("ollama", self.settings.model, length, tools, source)

    def chat(self, request: ChatRequest) -> ChatResponse:
        self._show()
        data = self.transport.post(self.settings.local_url + "/api/chat", {
            "model": self.settings.model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "stream": False, "options": {"num_predict": request.max_output_tokens},
            **({"format": request.response_schema} if request.response_schema is not None else {}),
        })
        if data.get("remote_model") or data.get("remote_host"):
            raise CloudConsentRequired("Ollama reported a remote model")
        message = data.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise ProviderProtocolError("Invalid Ollama response")
        return ChatResponse("ollama", self.settings.model, message["content"],
                            str(data.get("done_reason") or "complete"),
                            _count(data.get("prompt_eval_count")), _count(data.get("eval_count")))


class OpenAIProvider:
    def __init__(self, settings: ProviderSettings, transport: JsonTransport, api_key: str):
        self.settings = settings
        self.transport = transport
        self._api_key = api_key

    def capabilities(self) -> ModelCapabilities:
        return ModelCapabilities("openai", self.settings.model, None, None, "unknown")

    def chat(self, request: ChatRequest) -> ChatResponse:
        data = self.transport.post("https://api.openai.com/v1/responses", {
            "model": self.settings.model,
            "input": [{"role": m.role, "content": m.content} for m in request.messages],
            "max_output_tokens": request.max_output_tokens, "store": False,
            **({"text": {"format": {"type": "json_object"}}} if request.response_schema is not None else {}),
        }, api_key=self._api_key)
        if data.get("status") == "failed":
            raise ProviderProtocolError("OpenAI could not complete the response")
        output = data.get("output")
        if not isinstance(output, list):
            raise ProviderProtocolError("Invalid OpenAI response")
        texts: list[str] = []
        refused = False
        for item in output:
            if not isinstance(item, dict) or item.get("type") != "message":
                continue
            content = item.get("content")
            if not isinstance(content, list):
                continue
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "output_text" and isinstance(part.get("text"), str):
                    texts.append(part["text"])
                elif part.get("type") == "refusal" and isinstance(part.get("refusal"), str):
                    texts.append(part["refusal"])
                    refused = True
        if not texts:
            raise ProviderProtocolError("OpenAI returned no text output")
        usage = data.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        status = "refused" if refused else str(data.get("status") or "complete")
        return ChatResponse("openai", self.settings.model, "".join(texts), status,
                            _count(usage.get("input_tokens")), _count(usage.get("output_tokens")))
