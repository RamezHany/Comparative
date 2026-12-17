"""HTTP endpoints for health, telemetry, discovery, and model lifecycle."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse, StreamingResponse

from app.benchmarks.advisor import build_report, load_latest_results
from app.benchmarks.exporter import (
    export_leaderboard_csv,
    export_run_ai_review,
    export_run_csv,
)
from app.benchmarks.runner import RunConflictError, benchmark_runner
from app.benchmarks.suites import suite_summaries
from app.config import settings
from app.db import db
from app.schemas import (
    AuthStatusResponse,
    BenchmarkActiveRunResponse,
    BenchmarkCancelResponse,
    BenchmarkRunCreate,
    BenchmarkRunDetail,
    BenchmarkRunSummary,
    BenchmarkSuiteListResponse,
    DiscoveredModel,
    HardwareSnapshot,
    HealthResponse,
    LeaderboardResponse,
    LifecycleStatus,
    LoginRequest,
    LoginResponse,
    ModelActionRequest,
    ModelActionResponse,
    ModelsListResponse,
    ProviderStatus,
    ProviderType,
)
from app.services.auth import (
    CSRF_COOKIE_NAME,
    authenticated_username,
    check_login_throttle,
    create_token,
    login_limiter_key,
    record_login_failure,
    record_login_success,
    require_auth,
    revoke_token,
    token_candidates,
    verify_credentials,
)
from app.services.discovery import discover_all_models, matches_unsloth_key
from app.services.errors import safe_message
from app.services.hardware import get_hardware_snapshot
from app.services.lifecycle import lifecycle_manager

router = APIRouter(prefix="/api")

logger = logging.getLogger("ai-local-bench.csp")

_DISCOVERY_CACHE_TTL_SEC = 30.0
_discovery_cache: dict[
    str, tuple[float, list[DiscoveredModel], dict[ProviderType, ProviderStatus]]
] = {}


def _is_model_loaded(
    model: DiscoveredModel | Mapping[str, Any], lifecycle: LifecycleStatus
) -> bool:
    """Resolve a discovered model's residency against the live lifecycle state."""
    if isinstance(model, DiscoveredModel):
        provider = model.provider
        model_key = model.model_key
    else:
        provider = str(model["provider"])
        model_key = str(model["model_key"])
    if provider == "ollama":
        return model_key in lifecycle.loaded_ollama
    if provider == "unsloth":
        return any(
            matches_unsloth_key(key, model_key) for key in lifecycle.loaded_unsloth
        )
    return any(
        key == model_key or key.startswith(f"{model_key}@")
        for key in lifecycle.loaded_lmstudio
    )


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """Report that the backend process is alive."""
    return HealthResponse()


@router.get("/auth/me", response_model=AuthStatusResponse)
async def auth_me(request: Request) -> AuthStatusResponse:
    """Report the auth mode and whether the caller has a valid session."""
    username = authenticated_username(request)
    return AuthStatusResponse(
        auth_enabled=settings.auth_enabled,
        authenticated=username is not None or not settings.auth_enabled,
        username=username,
    )


def _uses_tls(request: Request) -> bool:
    """Detect TLS from the request or a trusted reverse-proxy header."""
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    return request.url.scheme == "https" or forwarded.lower() == "https"


@router.post("/auth/login", response_model=LoginResponse)
async def auth_login(
    request: LoginRequest, http_request: Request, response: Response
) -> LoginResponse:
    """Verify credentials when required and issue an HttpOnly session cookie."""
    limiter_key = login_limiter_key(http_request, request.username)
    if settings.auth_enabled:
        check_login_throttle(limiter_key)
        if not verify_credentials(request.username, request.password):
            record_login_failure(limiter_key)
            raise HTTPException(status_code=401, detail="Invalid username or password")
        username = request.username
    else:
        username = settings.auth_username
    record_login_success(limiter_key)
    token = create_token(username)
    csrf_token = secrets.token_urlsafe(24)
    response.set_cookie(
        settings.auth_cookie_name,
        token,
        httponly=True,
        samesite="lax",
        secure=_uses_tls(http_request),
        path="/",
        max_age=settings.auth_token_ttl_sec,
    )
    response.set_cookie(
        CSRF_COOKIE_NAME,
        csrf_token,
        httponly=False,
        samesite="lax",
        secure=_uses_tls(http_request),
        path="/",
        max_age=settings.auth_token_ttl_sec,
    )
    return LoginResponse(
        auth_enabled=settings.auth_enabled,
        authenticated=True,
        username=username or None,
    )


@router.post("/auth/logout", response_model=AuthStatusResponse)
async def auth_logout(http_request: Request, response: Response) -> AuthStatusResponse:
    """Revoke the presented session and drop the authentication cookies."""
    if settings.auth_enabled:
        for token in token_candidates(http_request):
            revoke_token(token)
    response.delete_cookie(settings.auth_cookie_name, path="/")
    response.delete_cookie(CSRF_COOKIE_NAME, path="/")
    return AuthStatusResponse(
        auth_enabled=settings.auth_enabled,
        authenticated=False,
        username=None,
    )


@router.post("/csp-report", status_code=204)
async def csp_report(http_request: Request) -> Response:
    """Accept Content-Security-Policy violation reports without echoing content."""
    try:
        payload = await http_request.json()
    except (ValueError, TypeError):
        payload = {}
    logger.info("CSP violation report: %s", payload)
    return Response(status_code=204)


@router.get(
    "/hardware/current",
    response_model=HardwareSnapshot,
    dependencies=[Depends(require_auth)],
)
async def hardware_current() -> HardwareSnapshot:
    """Return a live hardware snapshot without blocking the event loop."""
    return await asyncio.to_thread(get_hardware_snapshot)


@router.get(
    "/models",
    response_model=ModelsListResponse,
    dependencies=[Depends(require_auth)],
)
async def models(
    refresh: bool = False,
    include_embeddings: bool = False,
) -> ModelsListResponse:
    """List discovered models with provider status and current lifecycle state."""
    cache_key = str(include_embeddings)
    now = time.monotonic()
    cached = _discovery_cache.get(cache_key)
    if refresh or cached is None or now >= cached[0]:
        discovered, provider_status = await discover_all_models(
            include_embeddings=include_embeddings
        )
        cached = (now + _DISCOVERY_CACHE_TTL_SEC, discovered, provider_status)
        _discovery_cache[cache_key] = cached

    _, cached_models, cached_providers = cached
    lifecycle = await lifecycle_manager.get_loaded_models()
    hydrated_models = [
        model.model_copy(update={"is_loaded": _is_model_loaded(model, lifecycle)})
        for model in cached_models
    ]
    return ModelsListResponse(
        models=hydrated_models,
        providers=cached_providers,
        lifecycle=lifecycle,
    )


@router.get(
    "/lifecycle/status",
    response_model=LifecycleStatus,
    dependencies=[Depends(require_auth)],
)
async def lifecycle_status() -> LifecycleStatus:
    """Report which models are currently loaded in each provider."""
    return await lifecycle_manager.get_loaded_models()


@router.post(
    "/models/load",
    response_model=ModelActionResponse,
    dependencies=[Depends(require_auth)],
)
async def load_model(request: ModelActionRequest) -> ModelActionResponse:
    """Unload all models, then load the requested one exclusively."""
    error: str | None = None
    load_time_ms: float | None = None
    try:
        load_time_ms = await lifecycle_manager.load_model(
            request.provider, request.model_key
        )
    except (OSError, RuntimeError, ValueError) as exc:
        error = safe_message(exc, "Model action")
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


@router.post(
    "/models/unload",
    response_model=ModelActionResponse,
    dependencies=[Depends(require_auth)],
)
async def unload_model(request: ModelActionRequest) -> ModelActionResponse:
    """Unload one specific model from its provider."""
    error: str | None = None
    try:
        await lifecycle_manager.unload_model(request.provider, request.model_key)
    except (OSError, RuntimeError, ValueError) as exc:
        error = safe_message(exc, "Model action")
    lifecycle = await lifecycle_manager.get_loaded_models()
    return ModelActionResponse(
        provider=request.provider,
        model_key=request.model_key,
        action="unload",
        success=error is None,
        lifecycle=lifecycle,
        error=error,
    )


@router.post(
    "/models/unload-all",
    response_model=ModelActionResponse,
    dependencies=[Depends(require_auth)],
)
async def unload_all_models() -> ModelActionResponse:
    """Release every loaded model from all configured providers."""
    error: str | None = None
    try:
        await lifecycle_manager.unload_all()
    except (OSError, RuntimeError, ValueError) as exc:
        error = safe_message(exc, "Model action")
    lifecycle = await lifecycle_manager.get_loaded_models()
    return ModelActionResponse(
        action="unload-all",
        success=error is None and lifecycle.clean,
        lifecycle=lifecycle,
        error=error,
    )


async def _leaderboard() -> dict[str, Any]:
    """Build the recommendation report from the newest result per model and task."""
    results = await load_latest_results(db)
    return build_report(results)


@router.get(
    "/benchmarks/suites",
    response_model=BenchmarkSuiteListResponse,
    dependencies=[Depends(require_auth)],
)
async def benchmark_suites() -> BenchmarkSuiteListResponse:
    """List the fixed suites and tasks used for every model."""
    suites = suite_summaries()
    return BenchmarkSuiteListResponse(
        suites=suites,
        total_tasks=sum(suite["task_count"] for suite in suites),
    )


@router.post(
    "/benchmarks/runs",
    response_model=BenchmarkRunSummary,
    status_code=201,
    dependencies=[Depends(require_auth)],
)
async def create_benchmark_run(request: BenchmarkRunCreate) -> BenchmarkRunSummary:
    """Start a sequential benchmark run in the background."""
    try:
        kwargs: dict[str, Any] = {}
        if request.execution_provider != "native":
            kwargs["execution_provider"] = request.execution_provider
        if request.session_name and request.session_name.strip():
            kwargs["session_name"] = request.session_name.strip()
        created = await benchmark_runner.start_run(
            request.mode,
            request.model_ids,
            request.suite_ids,
            request.task_ids,
            **kwargs,
        )
    except RunConflictError as exc:
        raise HTTPException(
            status_code=409, detail=safe_message(exc, "Run conflict")
        ) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(
            status_code=400, detail=safe_message(exc, "Run request")
        ) from exc
    return BenchmarkRunSummary(**created)


@router.get(
    "/benchmarks/runs",
    response_model=list[BenchmarkRunSummary],
    dependencies=[Depends(require_auth)],
)
async def list_benchmark_runs(limit: int = 100) -> list[BenchmarkRunSummary]:
    """Return the most recent benchmark runs (limit clamped to 1..100)."""
    rows = await benchmark_runner.list_runs(limit)
    return [BenchmarkRunSummary.from_row(row) for row in rows]


@router.get(
    "/benchmarks/runs/active",
    response_model=BenchmarkActiveRunResponse,
    dependencies=[Depends(require_auth)],
)
async def active_benchmark_run() -> BenchmarkActiveRunResponse:
    """Return the active run and its events so a reopened tab can reconnect."""
    return BenchmarkActiveRunResponse(**await benchmark_runner.get_active_run_state())


@router.get(
    "/benchmarks/runs/{run_id}",
    response_model=BenchmarkRunDetail,
    dependencies=[Depends(require_auth)],
)
async def get_benchmark_run(run_id: str) -> BenchmarkRunDetail:
    """Return one run together with its task results."""
    row = await benchmark_runner.get_run(run_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    detail = BenchmarkRunSummary.from_row(row)
    results = await benchmark_runner.get_task_results(run_id)
    report = LeaderboardResponse(**build_report(results))
    return BenchmarkRunDetail(
        **detail.model_dump(), task_results=results, report=report
    )


@router.get(
    "/benchmarks/runs/{run_id}/stream", dependencies=[Depends(require_auth)]
)
async def stream_benchmark_run(run_id: str) -> StreamingResponse:
    """Stream live benchmark progress as Server-Sent Events."""
    if await benchmark_runner.get_run(run_id) is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    return StreamingResponse(
        benchmark_runner.event_stream(run_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/benchmarks/runs/{run_id}/cancel",
    response_model=BenchmarkCancelResponse,
    dependencies=[Depends(require_auth)],
)
async def cancel_benchmark_run(run_id: str) -> BenchmarkCancelResponse:
    """Request clean cooperative cancellation of an active run."""
    if await benchmark_runner.get_run(run_id) is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    cancelled = benchmark_runner.cancel_run(run_id)
    message = (
        "Cancellation requested; the run will stop after the current step."
        if cancelled
        else "The run is not active and cannot be cancelled."
    )
    return BenchmarkCancelResponse(
        run_id=run_id, cancelled=cancelled, message=message
    )


@router.get(
    "/benchmarks/runs/{run_id}/export.csv",
    response_class=PlainTextResponse,
    dependencies=[Depends(require_auth)],
)
async def export_benchmark_run_csv(run_id: str) -> PlainTextResponse:
    """Export one run's task results as UTF-8 CSV."""
    run = await benchmark_runner.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    results = await benchmark_runner.get_task_results(run_id)
    profiles = build_report(results)["profiles"]
    content = export_run_csv(run, results, profiles)
    return PlainTextResponse(
        content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="benchmark-run-{run_id}.csv"'
        },
    )


@router.get(
    "/benchmarks/runs/{run_id}/export-ai-review",
    response_class=PlainTextResponse,
    dependencies=[Depends(require_auth)],
)
async def export_benchmark_run_ai_review(run_id: str) -> PlainTextResponse:
    """Export one run as a full frontier-LLM verification & recommendation prompt."""
    run_row = await benchmark_runner.get_run(run_id)
    if run_row is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    run_summary = BenchmarkRunSummary.from_row(run_row).model_dump()
    results = await benchmark_runner.get_task_results(run_id)
    telemetry_samples = await db.get_run_telemetry(run_id)
    hardware = await asyncio.to_thread(lambda: get_hardware_snapshot().model_dump())
    report = build_report(results)
    content = export_run_ai_review(
        run_summary,
        results,
        report,
        hardware=hardware,
        telemetry_samples=telemetry_samples,
    )
    return PlainTextResponse(
        content,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="ai-review-run-{run_id}.md"'
        },
    )


@router.get(
    "/benchmarks/leaderboard",
    response_model=LeaderboardResponse,
    dependencies=[Depends(require_auth)],
)
async def benchmark_leaderboard() -> LeaderboardResponse:
    """Return category winners and the 'When to Use Each Model' profiles."""
    return LeaderboardResponse(**await _leaderboard())


@router.get(
    "/benchmarks/leaderboard/export.csv",
    response_class=PlainTextResponse,
    dependencies=[Depends(require_auth)],
)
async def export_leaderboard_csv_endpoint() -> PlainTextResponse:
    """Export the global leaderboard comparison as UTF-8 CSV."""
    report = await _leaderboard()
    return PlainTextResponse(
        export_leaderboard_csv(report),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="benchmark-leaderboard.csv"'},
    )
