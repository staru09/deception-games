"""The arena's web app: today the static site (the dashboard and the viewers' pages)."""
import mimetypes
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from starlette.exceptions import HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response

from .admin_api import router as admin_router
from .auth import router as auth_router
from .settings import Settings

FRONTEND_DIR = Path(__file__).resolve().parent.parent.parent / "frontend"
LOOPBACK_NAMES = {"127.0.0.1", "localhost", "::1"}
MISINFORMATION_PAGES = ("/misinformation/", "/misinformation/index.html")  # the Mafia page

for suffix, kind in {".jsonl": "application/x-ndjson", ".glb": "model/gltf-binary",
                     ".mjs": "text/javascript"}.items():
    mimetypes.add_type(kind, suffix)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    allowed_hosts = set(LOOPBACK_NAMES)
    if settings.public_origin:
        try:
            public_host = urlsplit(settings.public_origin).hostname
        except ValueError:
            public_host = None
        if public_host:
            allowed_hosts.add(public_host)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Every request must be addressed to a local name (or the public host): a page that
        # reaches 127.0.0.1 through DNS rebinding sends its own name as Host, and must read nothing.
        try:
            hostname = urlsplit("http://" + request.headers.get("host", "")).hostname
        except ValueError:
            hostname = None
        if not hostname or hostname not in allowed_hosts:
            response = JSONResponse({"error": "open http://127.0.0.1:8000/"}, status_code=403)
        else:
            response = await call_next(request)
        # The 3D models and textures (/<page>/assets/...) stay in the browser for a day; everything
        # else is fetched fresh: live games grow while watched, and the code changes while we work.
        cached = response.status_code in (200, 304) and request.url.path.split("/")[2:3] == ["assets"]
        response.headers["Cache-Control"] = "max-age=86400" if cached else "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"  # and no CORS header, ever
        return response

    @app.exception_handler(HTTPException)
    async def errors(request: Request, e: HTTPException):  # the dashboard reads {"error": ...}
        return JSONResponse({"error": e.detail}, status_code=e.status_code)

    app.include_router(auth_router)
    app.include_router(admin_router)

    @app.get("/{path:path}")
    async def site(path: str, request: Request):
        url_path = "/" + path
        if url_path in MISINFORMATION_PAGES:
            return FileResponse(FRONTEND_DIR / "mafia" / "index.html")
        try:
            file = (FRONTEND_DIR / path).resolve()
        except (OSError, ValueError):  # e.g. a null byte
            return Response(status_code=404)
        if file != FRONTEND_DIR and FRONTEND_DIR not in file.parents:
            return Response(status_code=404)
        if (file.is_dir() or url_path == "/misinformation") and not url_path.endswith("/"):  # relative URLs in the page need the slash
            query = request.url.query
            return Response(status_code=301, headers={"Location": url_path + "/" + (f"?{query}" if query else "")})
        if file.is_dir():
            file = file / "index.html"
        if not file.is_file():
            return Response(status_code=404)
        return FileResponse(file)

    return app
