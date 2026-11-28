"""
FastAPI application entrypoint.
"""

from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.auth.routes import auth_router
from app.core.config import settings
from app.db.mongo import ensure_indexes, close_clients, get_async_client
from app.core.rate_limit import get_redis, close_redis
from app.routes.chat import chat_router
from app.routes.conversations import conversations_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup / shutdown lifecycle."""
    # Startup
    await ensure_indexes()
    yield
    # Shutdown
    await close_clients()
    await close_redis()


app = FastAPI(
    title=settings.APP_NAME,
    lifespan=lifespan,
)

# ── Middleware ──

_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _extract_origin(url: str) -> str:
    parsed = urlparse(url.strip())
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


@app.middleware("http")
async def verify_origin_middleware(request: Request, call_next):
    """Enforce Origin / Referer matching FRONTEND_URL on state-changing requests."""
    if request.method.upper() in _STATE_CHANGING_METHODS:
        allowed_origin = _extract_origin(settings.FRONTEND_URL)
        origin = request.headers.get("origin")
        referer = request.headers.get("referer")

        if origin is not None:
            if _extract_origin(origin) != allowed_origin:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Invalid origin"},
                )
        elif referer is not None:
            if _extract_origin(referer) != allowed_origin:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Invalid origin"},
                )
        elif settings.is_prod:
            return JSONResponse(
                status_code=403,
                content={"detail": "Origin required"},
            )

    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.FRONTEND_URL],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routers ──

app.include_router(auth_router)
app.include_router(chat_router)
app.include_router(conversations_router)


# ── Health check ──

@app.get("/healthz")
async def healthz():
    """Ping MongoDB and Redis; return 200 or 503."""
    mongo_ok = False
    redis_ok = False

    try:
        result = await get_async_client().admin.command("ping")
        mongo_ok = result.get("ok") == 1.0
    except Exception:
        pass

    try:
        redis_ok = await get_redis().ping()
    except Exception:
        pass

    if mongo_ok and redis_ok:
        return {"ok": True, "mongo": "ok", "redis": "ok"}

    from fastapi.responses import JSONResponse
    return JSONResponse(
        status_code=503,
        content={
            "ok": False,
            "mongo": "ok" if mongo_ok else "unavailable",
            "redis": "ok" if redis_ok else "unavailable",
        },
    )
