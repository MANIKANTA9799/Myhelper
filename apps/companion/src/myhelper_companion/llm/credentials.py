from typing import Protocol

import keyring


class CredentialStoreError(RuntimeError):
    """The operating system credential store is unavailable."""


class CredentialStore(Protocol):
    def get(self) -> str | None: ...
    def set(self, value: str) -> None: ...
    def delete(self) -> None: ...


class OSCredentialStore:
    SERVICE = "MyHelper"
    ACCOUNT = "openai"
    _ALLOWED = frozenset({
        ("keyring.backends.Windows", "WinVaultKeyring"),
        ("keyring.backends.macOS", "Keyring"),
        ("keyring.backends.SecretService", "Keyring"),
        ("keyring.backends.kwallet", "DBusKeyring"),
    })

    def _backend(self):
        try:
            backend = keyring.get_keyring()
            identity = (type(backend).__module__, type(backend).__name__)
            if identity not in self._ALLOWED:
                raise CredentialStoreError("A supported OS credential store is required")
            return backend
        except Exception:
            raise CredentialStoreError("A supported OS credential store is required") from None

    def get(self) -> str | None:
        backend = self._backend()
        try:
            return backend.get_password(self.SERVICE, self.ACCOUNT)
        except Exception:
            raise CredentialStoreError("Could not read the OS credential store") from None

    def set(self, value: str) -> None:
        if not value or len(value) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in value):
            raise ValueError("Invalid API key")
        backend = self._backend()
        try:
            backend.set_password(self.SERVICE, self.ACCOUNT, value)
        except Exception:
            raise CredentialStoreError("Could not write the OS credential store") from None

    def delete(self) -> None:
        backend = self._backend()
        try:
            if backend.get_password(self.SERVICE, self.ACCOUNT) is not None:
                backend.delete_password(self.SERVICE, self.ACCOUNT)
        except Exception:
            raise CredentialStoreError("Could not delete the OS credential") from None
