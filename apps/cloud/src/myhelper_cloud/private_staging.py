"""Run one TLS-protected cloud instance bound to IPv4 loopback."""
import argparse
import os
from pathlib import Path
import ssl
from urllib.parse import urlsplit

import uvicorn

from myhelper_cloud.app import create_app
from myhelper_cloud.config import CloudConfig


def validate(config: CloudConfig, cert: Path, key: Path) -> int:
    url = urlsplit(config.base_url)
    if not config.secure_cookie or config.allow_local or url.hostname not in ("localhost", "127.0.0.1"):
        raise ValueError("Private staging requires an HTTPS localhost or 127.0.0.1 origin")
    if url.port is None or not 1024 <= url.port <= 65535:
        raise ValueError("Set an explicit unprivileged port in the staging origin")
    if not config.database.is_absolute() or config.database.is_dir():
        raise ValueError("Use an absolute path to a private SQLite database file")
    if not cert.is_file() or not key.is_file() or cert.resolve() == key.resolve():
        raise ValueError("Provide separate TLS certificate and key files")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(cert), str(key))
    return url.port


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cert", type=Path, required=True, help="TLS certificate chain in PEM format")
    parser.add_argument("--key", type=Path, required=True, help="TLS private key in PEM format")
    parser.add_argument("--check", action="store_true", help="Validate configuration without starting the service")
    args = parser.parse_args()
    try:
        if "MYHELPER_CLOUD_DATABASE" not in os.environ:
            raise ValueError("MYHELPER_CLOUD_DATABASE must be set explicitly")
        config = CloudConfig.from_env()
        port = validate(config, args.cert, args.key)
    except (KeyError, ValueError, OSError) as error:
        parser.error(str(error))
    if args.check:
        print("Private staging configuration is valid.")
        return
    if os.name != "nt":
        os.umask(0o077)
    uvicorn.run(create_app(config), host="127.0.0.1", port=port, workers=1,
                ssl_certfile=str(args.cert), ssl_keyfile=str(args.key),
                ssl_version=ssl.PROTOCOL_TLS_SERVER, proxy_headers=False, access_log=False,
                server_header=False, limit_concurrency=32, timeout_keep_alive=5)


if __name__ == "__main__":
    main()
