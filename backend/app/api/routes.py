"""HTTP endpoints for health, telemetry, discovery, and model lifecycle."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter

from app.schemas import (
    HealthResponse,
    LifecycleStatus,
    ModelActionRequest,
    ModelActionResponse,
)
from app.services.discovery import discover_all_models
from app.services.hardware import get_hardware_snapshot
from app.services.lifecycle import lifecycle_manager

router = APIRouter(prefix="/api")

_DISCOVERY_CACHE_TTL_SEC = 30.0
_discovery_cache: dict[str, dict[str, Any]] = {}


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """Report that the backend process is alive."""
    return HealthResponse()


@router.get("/hardware/current")
async def hardware_current() -> dict[str, Any]:
    """Return a live hardware snapshot."""
    return get_hardware_snapshot().model_dump()


@router.get("/models")
async def models(
    refresh: bool = False,
    include_embeddings: bool = False,
) -> dict[str, Any]:
    """List discovered models with provider status and current lifecycle state."""
    cache_key = str(include_embeddings)
    now = time.monotonic()
    cached = _discovery_cache.get(cache_key)
    if refresh or cached is None or now >= cached["expires"]:
        discovered, provider_status = await discover_all_models(
            include_embeddings=include_embeddings
        )
        cached = {
            "payload": {
                "models": [model.model_dump() for model in discovered],
                "providers": {
                    provider: status.model_dump()
                    for provider, status in provider_status.items()
                },
            },
            "expires": now + _DISCOVERY_CACHE_TTL_SEC,
        }
        _discovery_cache[cache_key] = cached

    lifecycle = await lifecycle_manager.get_loaded_models()
    return {**cached["payload"], "lifecycle": lifecycle.model_dump()}


@router.get("/lifecycle/status", response_model=LifecycleStatus)
async def lifecycle_status() -> LifecycleStatus:
    """Report which models are currently loaded in each provider."""
    return await lifecycle_manager.get_loaded_models()


@router.post("/models/load", response_model=ModelActionResponse)
async def load_model(request: ModelActionRequest) -> ModelActionResponse:
    """Unload all models, then load the requested one exclusively."""
    error: str | None = None
    load_time_ms: float | None = None
    try:
        load_time_ms = await lifecycle_manager.load_model(
            request.provider, request.model_key
        )
    except (OSError, RuntimeError, ValueError) as exc:
        error = str(exc)
    lifecycle = await lifecycle_manager.get_loaded_models()
    return ModelActionResponse(
        provider=request.provider,
        model_key=request.model_key,
        action="load",
        success=error is None,
        load_time_ms=load_time_ms,
        lifecycle=lifecycle,
        error=error,
    )


@router.post("/models/unload", response_model=ModelActionResponse)
async def unload_model(request: ModelActionRequest) -> ModelActionResponse:
    """Unload one specific model from its provider."""
    error: str | None = None
    try:
        await lifecycle_manager.unload_model(request.provider, request.model_key)
    except (OSError, RuntimeError, ValueError) as exc:
        error = str(exc)
    lifecycle = await lifecycle_manager.get_loaded_models()
    return ModelActionResponse(
        provider=request.provider,
        model_key=request.model_key,
        action="unload",
        success=error is None,
        lifecycle=lifecycle,
        error=error,
    )


@router.post("/models/unload-all", response_model=ModelActionResponse)
async def unload_all_models() -> ModelActionResponse:
    """Release every loaded model from both providers."""
    error: str | None = None
    try:
        await lifecycle_manager.unload_all()
    except (OSError, RuntimeError, ValueError) as exc:
        error = str(exc)
    lifecycle = await lifecycle_manager.get_loaded_models()
    return ModelActionResponse(
        action="unload-all",
        success=error is None and lifecycle.clean,
        lifecycle=lifecycle,
        error=error,
    )
