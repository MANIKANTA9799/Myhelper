from dataclasses import dataclass
import ipaddress
from typing import Literal
from urllib.parse import urlsplit

from myhelper_companion.storage.database import Database

ProviderName = Literal["ollama", "openai"]


def local_endpoint(value: str) -> str:
    try:
        url = urlsplit(value)
        host = url.hostname
        port = url.port
        if (url.scheme != "http" or not host or url.username is not None
                or url.password is not None or url.path not in ("", "/")
                or url.query or url.fragment or port == 0):
            raise ValueError
        if host.lower() == "localhost":
            host = "127.0.0.1"
        address = ipaddress.ip_address(host)
        if not address.is_loopback:
            raise ValueError
    except ValueError:
        raise ValueError("Ollama URL must be an HTTP loopback address") from None
    authority = f"[{address}]" if address.version == 6 else str(address)
    return f"http://{authority}" + (f":{port}" if port is not None else "")


@dataclass(frozen=True)
class ProviderSettings:
    provider: ProviderName
    model: str
    local_url: str = "http://127.0.0.1:11434"
    external_network_enabled: bool = False

    def __post_init__(self) -> None:
        if self.provider not in ("ollama", "openai"):
            raise ValueError("Unknown provider")
        if not self.model.strip() or len(self.model) > 200 or any(c.isspace() for c in self.model):
            raise ValueError("Invalid model name")
        if any(ord(c) < 32 or ord(c) == 127 for c in self.model):
            raise ValueError("Invalid model name")
        object.__setattr__(self, "local_url", local_endpoint(self.local_url))


class ProviderSettingsStore:
    def __init__(self, database: Database):
        self.database = database

    def get(self) -> ProviderSettings | None:
        with self.database.connect() as connection:
            row = connection.execute("SELECT * FROM provider_settings WHERE id = 1").fetchone()
        if row is None:
            return None
        return ProviderSettings(row["provider"], row["model"], row["local_url"],
                                bool(row["external_network_enabled"]))

    def save(self, settings: ProviderSettings) -> None:
        with self.database.transaction() as connection:
            connection.execute("""
                INSERT INTO provider_settings(id, provider, model, local_url, external_network_enabled)
                VALUES (1, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET provider = excluded.provider, model = excluded.model,
                    local_url = excluded.local_url,
                    external_network_enabled = excluded.external_network_enabled
            """, (settings.provider, settings.model, settings.local_url, int(settings.external_network_enabled)))
