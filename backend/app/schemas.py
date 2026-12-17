"""Pydantic v2 models shared by the services and the HTTP API."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

ProviderType = Literal["ollama", "lmstudio", "unsloth"]
ExecutionProvider = Literal["native", "unsloth"]


class DiscoveredModel(BaseModel):
    """A model reported by one of the local inference providers."""

    id: str
    provider: ProviderType
    model_key: str
    display_name: str
    model_type: Literal["llm", "embedding"]
    params: str | None = None
    quantization: str | None = None
    architecture: str | None = None
    size_bytes: int | None = None
    max_context_length: int | None = None
    trained_for_tool_use: bool | None = None
    vision: bool = False
    is_loaded: bool = False
    capabilities: list[str] = Field(default_factory=list)


class HardwareSnapshot(BaseModel):
    """A point-in-time view of host CPU, RAM, and NVIDIA GPU utilization."""

    timestamp: str
    cpu_percent: float
    cpu_freq_mhz: float | None = None
    cpu_cores: int
    ram_total_mb: float
    ram_used_mb: float
    ram_available_mb: float
    ram_percent: float
    gpu_available: bool = False
    gpu_backend: str = "unavailable"
    gpu_name: str | None = None
    vram_total_mb: float | None = None
    vram_used_mb: float | None = None
    vram_percent: float | None = None
    gpu_util_percent: float | None = None
    gpu_temp_c: float | None = None


class ProviderStatus(BaseModel):
    """Reachability and discovery details for a single provider."""

    reachable: bool
    model_count: int = 0
    source: str = "unknown"
    error: str | None = None
    limited: bool = False


class ModelActionRequest(BaseModel):
    """Request body for load and unload operations."""

    provider: ProviderType
    model_key: str = Field(min_length=1)


class LifecycleStatus(BaseModel):
    """Currently resident models and whether the inference memory is clean."""

    loaded_ollama: list[str] = Field(default_factory=list)
    loaded_lmstudio: list[str] = Field(default_factory=list)
    loaded_unsloth: list[str] = Field(default_factory=list)
    unreachable_providers: list[str] = Field(default_factory=list)
    clean: bool = True


class ModelActionResponse(BaseModel):
    """Result of a load, unload, or unload-all operation."""

    provider: ProviderType | None = None
    model_key: str | None = None
    action: str
    success: bool
    load_time_ms: float | None = None
    lifecycle: LifecycleStatus
    error: str | None = None


class HealthResponse(BaseModel):
    """Basic service health payload."""

    status: str = "ok"
    service: str = "ai-local-bench-backend"
    timestamp: str = Field(default_factory=lambda: datetime.now().astimezone().isoformat())


class LoginRequest(BaseModel):
    """Credentials submitted from the login form."""

    username: str = Field("", max_length=256)
    password: str = Field("", max_length=1024)


class AuthStatusResponse(BaseModel):
    """Authentication mode and the caller's current session state."""

    auth_enabled: bool
    authenticated: bool
    username: str | None = None


class LoginResponse(AuthStatusResponse):
    """Successful login payload; the session token stays in an HttpOnly cookie."""


class BenchmarkTaskInfo(BaseModel):
    """Public description of one fixed benchmark task."""

    id: str
    title: str
    category: str
    uses_tools: bool
    tool_env: str


class BenchmarkSuiteInfo(BaseModel):
    """Public description of one fixed benchmark suite."""

    id: str
    title: str
    description: str
    task_count: int
    tasks: list[BenchmarkTaskInfo]


class BenchmarkSuiteListResponse(BaseModel):
    """All available suites and the total number of fixed tasks."""

    suites: list[BenchmarkSuiteInfo]
    total_tasks: int


class BenchmarkRunCreate(BaseModel):
    """Request body for starting a benchmark run."""

    mode: Literal["full", "custom"] = "full"
    execution_provider: ExecutionProvider = "native"
    session_name: str | None = Field(default=None, max_length=120)
    model_ids: list[str] = Field(default_factory=list)
    suite_ids: list[str] = Field(default_factory=list)
    task_ids: list[str] = Field(default_factory=list)


class BenchmarkRunSummary(BaseModel):
    """A benchmark run as returned by the API."""

    id: str
    created_at: str
    finished_at: str | None = None
    status: str
    mode: str
    execution_provider: ExecutionProvider = "native"
    session_name: str = ""
    selected_models: list[str] = Field(default_factory=list)
    selected_suites: list[str] = Field(default_factory=list)
    selected_tasks: list[str] = Field(default_factory=list)
    summary: dict[str, Any] | None = None
    error: str | None = None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "BenchmarkRunSummary":
        """Decode the JSON columns of a database row."""
        raw_runtime = str(row.get("execution_provider") or "native")
        execution_provider: ExecutionProvider = (
            "unsloth" if raw_runtime == "unsloth" else "native"
        )
        return cls(
            id=str(row["id"]),
            created_at=str(row["created_at"]),
            finished_at=row.get("finished_at"),
            status=str(row["status"]),
            mode=str(row["mode"]),
            execution_provider=execution_provider,
            session_name=str(row.get("session_name") or ""),
            selected_models=json.loads(row.get("selected_models_json") or "[]"),
            selected_suites=json.loads(row.get("selected_suites_json") or "[]"),
            selected_tasks=json.loads(row.get("selected_tasks_json") or "[]"),
            summary=json.loads(row["summary_json"]) if row.get("summary_json") else None,
            error=row.get("error"),
        )


class ModelsListResponse(BaseModel):
    """Discovered models alongside provider health and live residency state."""

    models: list[DiscoveredModel] = Field(default_factory=list)
    providers: dict[ProviderType, ProviderStatus] = Field(default_factory=dict)
    lifecycle: LifecycleStatus


class CategoryWinner(BaseModel):
    """Winning model and measured metric for one comparison category."""

    key: str
    model_id: str | None = None
    display_name: str | None = None
    provider: str | None = None
    value: float | None = None


class ModelProfile(BaseModel):
    """Aggregated scores, latency, memory footprint, and recommendations for one model."""

    model_id: str
    display_name: str
    provider: str
    overall_score: float
    pass_rate: float
    avg_tokens_per_sec: float
    avg_ttft_ms: float
    peak_vram_mb: float
    peak_ram_mb: float
    category_scores: dict[str, float] = Field(default_factory=dict)
    strengths: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    recommended_for: list[str] = Field(default_factory=list)
    avoid_for: list[str] = Field(default_factory=list)
    when_to_use: str = ""


class TaskResultResponse(BaseModel):
    """Recorded execution, prompt, raw output, and score breakdown for one task."""

    id: int | None = None
    run_id: str
    model_id: str
    provider: str
    model_key: str = ""
    suite_id: str
    task_id: str
    task_title: str | None = None
    category: str | None = None
    status: str
    score: float | None = None
    max_score: float | None = None
    passed: int | bool = 0
    load_time_ms: float | None = None
    ttft_ms: float | None = None
    duration_ms: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    tokens_per_sec: float | None = None
    peak_ram_mb: float | None = None
    peak_vram_mb: float | None = None
    avg_cpu_percent: float | None = None
    avg_gpu_util_percent: float | None = None
    system_prompt: str | None = None
    user_prompt: str | None = None
    raw_output: str | None = None
    tool_trace_json: str | list[dict[str, Any]] | None = None
    score_breakdown_json: str | dict[str, Any] | None = None
    error: str | None = None
    created_at: str = ""


class BenchmarkEventRecord(BaseModel):
    """One persisted or live benchmark progress event."""

    event: str
    run_id: str
    timestamp: str
    data: dict[str, Any] = Field(default_factory=dict)


class LeaderboardResponse(BaseModel):
    """Category winners and per-model usage recommendations."""

    generated_at: str
    model_count: int
    task_count: int
    winners: dict[str, CategoryWinner] = Field(default_factory=dict)
    profiles: list[ModelProfile] = Field(default_factory=list)


class BenchmarkRunDetail(BenchmarkRunSummary):
    """A run with its task results and a report derived from those results."""

    task_results: list[TaskResultResponse] = Field(default_factory=list)
    report: LeaderboardResponse | None = None


class BenchmarkCancelResponse(BaseModel):
    """Result of a cooperative cancellation request."""

    run_id: str
    cancelled: bool
    message: str


class BenchmarkActiveRunResponse(BaseModel):
    """Active run plus replayable progress events for a reconnecting browser tab."""

    active: bool
    run: BenchmarkRunDetail | None = None
    events: list[BenchmarkEventRecord] = Field(default_factory=list)
