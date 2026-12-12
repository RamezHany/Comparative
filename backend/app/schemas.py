"""Pydantic v2 models shared by the services and the HTTP API."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

ProviderType = Literal["ollama", "lmstudio"]


class DiscoveredModel(BaseModel):
    """A model reported by one of the two local inference providers."""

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


class ModelActionRequest(BaseModel):
    """Request body for load and unload operations."""

    provider: ProviderType
    model_key: str = Field(min_length=1)


class LifecycleStatus(BaseModel):
    """Currently resident models and whether the inference memory is clean."""

    loaded_ollama: list[str] = Field(default_factory=list)
    loaded_lmstudio: list[str] = Field(default_factory=list)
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
    service: str = "local-llm-benchmark-backend"
    timestamp: str = Field(default_factory=lambda: datetime.now().astimezone().isoformat())
