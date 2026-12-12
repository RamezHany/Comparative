"""FastAPI application entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.finder_routes import router as finder_router
from app.api.routes import router
from app.config import settings
from app.db import db, init_db


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize storage and close runs orphaned by an earlier shutdown."""
    await init_db()
    await db.mark_stale_running_runs_interrupted(
        finished_at=datetime.now().astimezone().isoformat(),
        error_msg="Run interrupted by server restart",
    )
    yield


app = FastAPI(
    title="Local LLM Benchmark API",
    version="0.1.0",
    description="Discovery, telemetry, and strict sequential lifecycle for local models.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)
app.include_router(finder_router)
