import httpx

from myhelper_companion.llm.config import ProviderSettings, ProviderSettingsStore
from myhelper_companion.llm.credentials import CredentialStore, OSCredentialStore
from myhelper_companion.llm.providers import (
    ChatRequest, ChatResponse, CloudConsentRequired, CredentialMissing, JsonTransport,
    ModelCapabilities, ModelProvider, OllamaProvider, OpenAIProvider, ProviderError, ProviderNotConfigured,
)


class ProviderConfigChanged(ProviderError):
    """The selected provider changed after a request was prepared."""


class ProviderManager:
    def __init__(
        self, settings: ProviderSettingsStore, credentials: CredentialStore | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self.settings = settings
        self.credentials = credentials if credentials is not None else OSCredentialStore()
        self.transport = JsonTransport(transport)

    def configure(self, settings: ProviderSettings) -> None:
        self.settings.save(settings)

    def _selected(
        self, *, allow_external: bool, expected: ProviderSettings | None = None
    ) -> ModelProvider:
        settings = self.settings.get()
        if settings is None:
            raise ProviderNotConfigured("Configure a provider and model first")
        if expected is not None and settings != expected:
            raise ProviderConfigChanged("Provider configuration changed")
        if settings.provider == "ollama":
            return OllamaProvider(settings, self.transport)
        if not settings.external_network_enabled or not allow_external:
            raise CloudConsentRequired("External requests require network access and per-request consent")
        key = self.credentials.get()
        if not key:
            raise CredentialMissing("Configure the OpenAI credential first")
        return OpenAIProvider(settings, self.transport, key)

    def chat(
        self, request: ChatRequest, *, allow_external: bool = False,
        expected: ProviderSettings | None = None,
    ) -> ChatResponse:
        return self._selected(allow_external=allow_external, expected=expected).chat(request)

    def capabilities(
        self, *, allow_external: bool = False, expected: ProviderSettings | None = None
    ) -> ModelCapabilities:
        return self._selected(allow_external=allow_external, expected=expected).capabilities()
