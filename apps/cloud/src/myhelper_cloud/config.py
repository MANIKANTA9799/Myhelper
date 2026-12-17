from dataclasses import dataclass, field
import os
from pathlib import Path
from urllib.parse import urlsplit


def validate_url(value: str, *, allow_local: bool = False, origin: bool = False) -> str:
    if any(c.isspace() or ord(c) < 32 for c in value):
        raise ValueError("Invalid URL characters")
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        raise ValueError("Invalid URL port") from None
    local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if (not value.startswith(parsed.scheme + "://") or not parsed.hostname or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or (origin and parsed.path not in ("", "/"))
            or not (parsed.scheme == "https" or (allow_local and local and parsed.scheme == "http"))
            or (port is not None and not 1 <= port <= 65535)):
        raise ValueError("HTTPS URL required, with no credentials, query or fragment")
    return value.rstrip("/") if origin else value


@dataclass(frozen=True)
class CloudConfig:
    base_url: str
    issuer: str
    client_id: str
    client_secret: str = field(repr=False)
    session_secret: str = field(repr=False)
    database: Path
    allow_local: bool = False

    def __post_init__(self):
        object.__setattr__(self, "base_url", validate_url(self.base_url, allow_local=self.allow_local, origin=True))
        object.__setattr__(self, "issuer", validate_url(self.issuer, allow_local=self.allow_local))
        if not self.client_id or not self.client_secret or len(self.session_secret) < 32:
            raise ValueError("OIDC credentials and a session secret of at least 32 characters are required")

    @property
    def secure_cookie(self) -> bool:
        return self.base_url.startswith("https://")

    @classmethod
    def from_env(cls):
        return cls(os.environ["MYHELPER_CLOUD_URL"], os.environ["MYHELPER_OIDC_ISSUER"],
                   os.environ["MYHELPER_OIDC_CLIENT_ID"], os.environ["MYHELPER_OIDC_CLIENT_SECRET"],
                   os.environ["MYHELPER_SESSION_SECRET"],
                   Path(os.environ.get("MYHELPER_CLOUD_DATABASE", "myhelper-cloud.sqlite3")),
                   os.environ.get("MYHELPER_ALLOW_LOCAL_HTTP") == "1")
