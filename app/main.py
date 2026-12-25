import json
import logging
import os
import re
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import settings
from app.api import auth, documents, retrieval, chat, usage, evals, workspaces

logger = logging.getLogger("documind")

_SAFE_REQUEST_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")
_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_IS_PROD = settings.ENVIRONMENT.lower() == "production"


def _prewarm_local_models_background() -> None:
    try:
        if settings.EMBEDDING_PROVIDER == "local":
            from app.services.embeddings import get_fastembed_model
            get_fastembed_model()
        if settings.ENABLE_RERANKER:
            from app.services.reranker import get_reranker_model
            get_reranker_model()
        logger.info("Pre-warmed local FastEmbed ONNX models.")
    except Exception as e:
        logger.warning("Local model prewarm skipped: %s", e)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    if settings.PREWARM_LOCAL_MODELS:
        threading.Thread(target=_prewarm_local_models_background, daemon=True).start()
    yield


app = FastAPI(
    title=settings.APP_NAME,
    description="Multi-Tenant RAG SaaS Platform with LangGraph, LangChain & Google Gemini",
    version="2.0.0",
    lifespan=_lifespan,
    # Disable interactive OpenAPI docs in production deployments
    docs_url=None if _IS_PROD else "/docs",
    redoc_url=None if _IS_PROD else "/redoc",
    openapi_url=None if _IS_PROD else "/openapi.json",
)


def _extract_origin(url_value: str) -> str:
    parsed = urlparse(url_value)
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def _expected_request_origin(request: Request) -> str:
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    scheme = forwarded_proto if forwarded_proto in ("http", "https") else request.url.scheme.lower()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip().lower()
    return f"{scheme}://{host}" if host else ""


def _is_same_origin_request(request: Request) -> bool:
    """
    Validates Origin / Referer on browser-originated cookie-authenticated mutations
    to prevent cross-site request forgery (CSRF), including multipart uploads and login CSRF.
    """
    origin_hdr = request.headers.get("origin")
    referer_hdr = request.headers.get("referer")
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").lower()

    if sec_fetch_site == "cross-site":
        return False

    expected = _expected_request_origin(request)
    if not expected:
        return True

    if origin_hdr:
        if origin_hdr.lower() == "null":
            return False
        return _extract_origin(origin_hdr) == expected

    if referer_hdr:
        return _extract_origin(referer_hdr) == expected

    # Non-browser API clients (curl, TestClient) omit Origin/Referer/Sec-Fetch-Site
    return True


@app.middleware("http")
async def security_and_observability_middleware(request: Request, call_next):
    # 1. Sanitize request ID to prevent structured log / header injection
    raw_req_id = request.headers.get("X-Request-ID", "")
    request_id = raw_req_id if _SAFE_REQUEST_ID_RE.match(raw_req_id) else uuid.uuid4().hex[:12]

    # 2. CSRF origin verification for state-changing /api/* requests using cookies or auth endpoints
    if request.method in _STATE_CHANGING_METHODS and request.url.path.startswith("/api/"):
        has_cookie_auth = "sb_access_token" in request.cookies or request.url.path.startswith("/api/auth/")
        has_bearer_only = request.headers.get("authorization", "").startswith("Bearer ") and not has_cookie_auth
        if not has_bearer_only and not _is_same_origin_request(request):
            return JSONResponse(
                status_code=403,
                content={"detail": "Cross-site state-changing request rejected."},
            )

    start = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = round((time.perf_counter() - start) * 1000, 1)

    # 3. Hardened response security headers
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Process-Time-Ms"] = str(elapsed_ms)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"

    # Avoid caching private authenticated API responses in shared proxies/browsers
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")

    # Apply strict framing/object/base CSP to SPA HTML & API responses (skip Swagger UI assets in dev)
    if not request.url.path.startswith(("/docs", "/redoc", "/openapi.json")):
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com data:; "
            "img-src 'self' data: blob:; "
            "connect-src 'self'; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "form-action 'self'; "
            "frame-ancestors 'none'",
        )

    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if request.url.scheme == "https" or forwarded_proto == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

    # 4. Safe JSON-encoded structured logging (immune to log injection)
    if request.url.path.startswith("/api/") or request.url.path == "/health":
        logger.info(
            json.dumps(
                {
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "latency_ms": elapsed_ms,
                }
            )
        )
    return response


# Static directory setup
os.makedirs("static", exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")

# Mount API Routers
app.include_router(auth.router)
app.include_router(documents.router)
app.include_router(retrieval.router)
app.include_router(chat.router)
app.include_router(usage.router)
app.include_router(evals.router)
app.include_router(workspaces.router)


@app.get("/health", tags=["System"])
async def health_check():
    return {
        "status": "ok",
        "app": settings.APP_NAME,
        "environment": settings.ENVIRONMENT,
    }


FRONTEND_DIST = Path("frontend/dist").resolve()


def _resolve_safe_spa_file(full_path: str) -> Path | None:
    """
    Strictly resolves a requested SPA relative path inside FRONTEND_DIST.
    Blocks absolute paths, path traversal (..), null bytes, backslashes, and symlinks.
    """
    if not full_path or "\x00" in full_path or "\\" in full_path:
        return None
    if full_path.startswith("/") or ".." in Path(full_path).parts:
        return None

    candidate = (FRONTEND_DIST / full_path).resolve()
    try:
        if not candidate.is_relative_to(FRONTEND_DIST):
            return None
    except ValueError:
        return None

    if candidate.is_symlink() or not candidate.is_file():
        return None
    return candidate


if FRONTEND_DIST.is_dir():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", response_class=HTMLResponse)
    async def serve_spa(request: Request, full_path: str):
        if full_path.startswith("api/") or full_path in ("docs", "redoc", "openapi.json"):
            return HTMLResponse(status_code=404)

        safe_file = _resolve_safe_spa_file(full_path)
        if safe_file is not None:
            return FileResponse(str(safe_file))

        # Reject explicit path traversal attempts instead of serving index.html
        if ".." in full_path or "\\" in full_path or "\x00" in full_path:
            return HTMLResponse(status_code=400)

        return FileResponse(str(FRONTEND_DIST / "index.html"))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host=settings.HOST, port=settings.PORT, reload=True)
