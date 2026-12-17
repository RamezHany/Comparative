"""Pydantic models for hardware-fit scoring and GGUF model discovery."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas import HardwareSnapshot, ProviderType

FitTier = Literal["full_gpu", "hybrid_gpu_ram", "cpu_tight", "wont_fit"]

_TARGET_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]*$")


class HardwareBudget(BaseModel):
    """Usable memory budget derived from one live hardware snapshot."""

    vram_total_mb: float | None
    vram_free_mb: float | None
    ram_total_mb: float
    ram_available_mb: float
    recommended_max_model_gb: float


class InstalledModelFit(BaseModel):
    """Memory fit assessment for one locally installed model."""

    model_id: str
    provider: ProviderType
    model_key: str
    display_name: str
    params: str | None = None
    quantization: str | None = None
    size_gb: float
    estimated_vram_mb: float
    estimated_total_mb: float
    fit_tier: FitTier
    fit_label: str
    fit_score: float
    trained_for_tool_use: bool | None = None
    max_context_length: int | None = None
    estimate_source: Literal["lms_estimate", "size_heuristic"]
    reason: str


class InstalledFitResponse(BaseModel):
    """Ranked fit assessments for every installed non-embedding model."""

    hardware: HardwareSnapshot
    budget: HardwareBudget
    recommendations: list[InstalledModelFit] = Field(default_factory=list)


class FinderSearchResult(BaseModel):
    """A downloadable GGUF model scored against the current hardware budget."""

    repo_id: str
    model_name: str
    author: str | None = None
    downloads: int = 0
    likes: int = 0
    recommended_quant: str | None = None
    estimated_size_gb: float | None = None
    fit_tier: FitTier
    fit_label: str
    fit_score: float
    tool_calling_likely: bool = False
    tags: list[str] = Field(default_factory=list)
    lms_install_command: str
    reason: str


class FinderSearchResponse(BaseModel):
    """Search query context and hardware-scored downloadable models."""

    query: str
    use_case: str
    hardware: HardwareSnapshot
    budget: HardwareBudget
    results: list[FinderSearchResult] = Field(default_factory=list)


class FinderInstallRequest(BaseModel):
    """Request body for starting an `lms get` download."""

    provider: Literal["lmstudio"] = "lmstudio"
    target: str = Field(min_length=1)

    @field_validator("target")
    @classmethod
    def validate_target(cls, value: str) -> str:
        """Reject shells, whitespace, and any character outside a model identifier."""
        if not _TARGET_PATTERN.fullmatch(value):
            raise ValueError(
                "target must start with a letter or digit and contain only "
                "letters, digits, '.', '_', ':', '/', '@', or '-'"
            )
        return value


class FinderInstallJob(BaseModel):
    """Progress snapshot for one background LM Studio download."""

    job_id: str
    provider: str
    target: str
    status: Literal["downloading", "completed", "failed"]
    command: str
    output_tail: list[str] = Field(default_factory=list)
    error: str | None = None
