import argparse
import os
from pathlib import Path
import secrets

from fastapi import FastAPI
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles
import uvicorn

from myhelper_companion.api import create_app
from myhelper_companion.repository.indexer import RepositoryIndexer
from myhelper_companion.storage.database import Database


def create_web_app(api: FastAPI, web_dir: Path) -> FastAPI:
    if not (web_dir / "index.html").is_file():
        raise ValueError("web directory must contain index.html")
    web = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    web.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @web.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
            "frame-ancestors 'none'; base-uri 'self'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    web.mount("/api", api)
    web.mount("/", StaticFiles(directory=web_dir, html=True))
    return web


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the MyHelper local companion")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--web-dir", type=Path, help="Directory containing the built web app")
    parser.add_argument("--database", type=Path, help="Use a custom local SQLite database")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")

    configured = os.environ.get("MYHELPER_API_TOKEN")
    token = configured or secrets.token_urlsafe(32)
    try:
        app = create_app(token=token, index=RepositoryIndexer(Database(args.database)))
        if args.web_dir:
            web_dir = args.web_dir.resolve()
            app = create_web_app(app, web_dir)
    except ValueError as error:
        parser.error(str(error))
    if not configured:
        print(f"MyHelper API token: {token}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
