"""FastAPI application entrypoint."""

from __future__ import annotations

import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from app.api.finder_routes import router as finder_router
from app.api.routes import router
from app.config import settings
from app.db import WORKER_ID, db, init_db
from app.services.auth import CSRF_COOKIE_NAME


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize storage and close runs orphaned by an earlier shutdown."""
    await init_db()
    now = datetime.now().astimezone()
    await db.mark_stale_running_runs_interrupted(
        finished_at=now.isoformat(),
        error_msg="Run interrupted by server restart",
        worker_id=WORKER_ID,
        stale_before=(now - timedelta(hours=1)).isoformat(),
    )
    yield


app = FastAPI(
    title="AI Local Bench API",
    version="1.2.0",
    description="Discovery, telemetry, and strict sequential lifecycle for local models.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-CSRF-Token"],
)


@app.middleware("http")
async def csrf_protection(
    request: Request, call_next: RequestResponseEndpoint
) -> Response:
    """Require a double-submit token for cookie-authenticated mutations."""
    if (
        settings.auth_enabled
        and request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and request.cookies.get(settings.auth_cookie_name)
        and request.url.path not in {"/api/auth/login", "/api/csp-report"}
    ):
        cookie_token = request.cookies.get(CSRF_COOKIE_NAME, "")
        header_token = request.headers.get("X-CSRF-Token", "")
        if not cookie_token or not hmac.compare_digest(cookie_token, header_token):
            return JSONResponse(
                status_code=403, content={"detail": "CSRF token missing or invalid"}
            )
    return await call_next(request)


app.include_router(router)
app.include_router(finder_router)
