"""Hardware-fit scoring for installed models and GGUF model discovery."""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import time
import uuid
from collections import deque
from collections.abc import Mapping
from contextlib import suppress
from typing import Any, Literal

import httpx

from app.config import settings
from app.finder_schemas import (
    FitTier,
    FinderInstallJob,
    FinderSearchResponse,
    FinderSearchResult,
    HardwareBudget,
    InstalledFitResponse,
    InstalledModelFit,
)
from app.schemas import DiscoveredModel, HardwareSnapshot
from app.services.discovery import discover_all_models, run_lms, validate_model_key
from app.services.hardware import get_hardware_snapshot

logger = logging.getLogger(__name__)

_MB = 1024 * 1024
_GB = 1024 * 1024 * 1024
_GPU_HEADROOM = 0.85
_RAM_HEADROOM = 0.90
_ESTIMATE_CACHE_TTL_SEC = 300.0
_ESTIMATE_CACHE_MAX = 256
_MAX_TRACKED_JOBS = 100
_ESTIMATE_TIMEOUT_SEC = 6.0
_INSTALL_TIMEOUT_SEC = 900.0
_TAIL_LINES = 40
_HF_BASE_URL = "https://huggingface.co"
_SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_estimate_cache: dict[
    str, tuple[float, tuple[float | None, float | None, str | None]]
] = {}

_USE_CASE_QUERIES = {
    "coding": "qwen coder gguf",
    "seo_writing": "gemma instruct gguf",
    "tool_calling": "qwen tools gguf",
    "lightweight": "4b gguf",
}

_Q4_GB_PER_BILLION = 0.6
_QUANT_PREFERENCE = (
    "Q4_K_M",
    "IQ4_XS",
    "Q5_K_M",
    "Q4_0",
    "Q8_0",
    "Q6_K",
    "Q5_0",
    "Q3_K_M",
    "IQ2_XXS",
    "F16",
    "F32",
)
_QUANT_SCALE = {
    "Q2": 0.65,
    "IQ2": 0.60,
    "Q3": 0.78,
    "Q4": 1.00,
    "IQ4": 0.85,
    "Q5": 1.22,
    "IQ5": 1.05,
    "Q6": 1.44,
    "Q8": 1.90,
    "IQ8": 1.50,
    "BF16": 3.50,
    "F16": 3.50,
    "F32": 6.50,
}
_BITS_PER_PARAM = {
    "Q4_0": 4.5,
    "Q4_K_M": 4.75,
    "Q5_K_M": 5.5,
    "Q6_K": 6.5,
    "Q8_0": 8.5,
    "F16": 16.0,
    "F32": 32.0,
}

_QUANT_RE = re.compile(
    r"(?:^|[^A-Za-z0-9])(IQ\d[A-Za-z0-9_]*|Q\d[A-Za-z0-9_]*|F16|F32|BF16)"
    r"(?=$|[^A-Za-z0-9])",
    re.IGNORECASE,
)
_PARAM_RE = re.compile(r"(?<!\d)(\d+(?:\.\d+)?)\s*B(?![A-Za-z0-9])", re.IGNORECASE)
_SIZE_PARAM_RE = re.compile(r"(?<!\d)(\d+(?:\.\d+)?)\s*([BM])(?!\w)", re.IGNORECASE)
_TARGET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]*$")


def compute_hardware_budget(snapshot: HardwareSnapshot) -> HardwareBudget:
    """Derive the memory a model may use without starving the host."""
    ram_available_mb = max(0.0, snapshot.ram_available_mb)
    vram_total_mb = snapshot.vram_total_mb
    if (
        not snapshot.gpu_available
        or vram_total_mb is None
        or vram_total_mb <= 0
    ):
        vram_total_mb = None
        vram_free_mb = 0.0
        recommended_max_model_gb = round(ram_available_mb * 0.60 / 1024, 2)
    else:
        vram_used_mb = max(0.0, snapshot.vram_used_mb or 0.0)
        vram_free_mb = max(0.0, vram_total_mb - vram_used_mb)
        recommended_max_model_gb = round(vram_free_mb * _GPU_HEADROOM / 1024, 2)

    return HardwareBudget(
        vram_total_mb=vram_total_mb,
        vram_free_mb=vram_free_mb,
        ram_total_mb=snapshot.ram_total_mb,
        ram_available_mb=ram_available_mb,
        recommended_max_model_gb=recommended_max_model_gb,
    )


def _parse_memory_mb(output: str, label: str) -> float | None:
    pattern = re.compile(
        rf"{label}:\s*([0-9]+(?:\.[0-9]+)?)\s*(GiB|MiB|GB|MB)",
        re.IGNORECASE,
    )
    match = pattern.search(output)
    if match is None:
        return None
    value = float(match.group(1))
    unit = match.group(2).lower()
    factor = 1024.0 if unit == "gib" else 1000.0 if unit == "gb" else 1.0
    return round(value * factor, 2)


def parse_lms_estimate(output: str) -> tuple[float | None, float | None, str | None]:
    """Parse `lms load --estimate-only` output into VRAM, total MB, and verdict."""
    if not output or not output.strip():
        return None, None, None
    vram_mb = _parse_memory_mb(output, "Estimated GPU Memory")
    total_mb = _parse_memory_mb(output, "Estimated Total Memory")
    if vram_mb is None and total_mb is not None:
        vram_mb = total_mb
    verdict_match = re.search(
        r"^\s*Estimate:\s*(.+)$", output, re.IGNORECASE | re.MULTILINE
    )
    verdict = verdict_match.group(1).strip() if verdict_match else None
    return vram_mb, total_mb, verdict


def classify_fit(
    estimated_total_mb: float,
    budget: HardwareBudget,
    *,
    prefer_tools: bool = False,
    tool_capable: bool | None = None,
) -> tuple[FitTier, str, float, str]:
    """Score a memory estimate against the budget and explain the verdict.

    A full-GPU fit keeps about 15 percent of free VRAM in reserve for context
    and activations. A hybrid fit leaves about 10 percent of RAM free. Tool
    preference only adjusts the score and reason, never the memory tier.
    """
    vram_free_mb = budget.vram_free_mb or 0.0
    ram_available_mb = max(0.0, budget.ram_available_mb)
    total_available_mb = vram_free_mb + ram_available_mb
    gpu_target_mb = vram_free_mb * _GPU_HEADROOM
    hybrid_target_mb = vram_free_mb + ram_available_mb * _RAM_HEADROOM

    if estimated_total_mb <= 0:
        tier: FitTier = "wont_fit"
        label = "Won't fit - unknown memory requirement"
        score = 0.0
        reason = "No usable memory estimate is available for this model."
    elif gpu_target_mb > 0 and estimated_total_mb <= gpu_target_mb:
        tier = "full_gpu"
        label = "Full GPU - fits with headroom"
        score = 90.0 + 10.0 * (1.0 - estimated_total_mb / gpu_target_mb)
        reason = (
            f"Needs {estimated_total_mb:,.0f} MB and fits within "
            f"{vram_free_mb:,.0f} MB of free VRAM, leaving about "
            f"{gpu_target_mb - estimated_total_mb:,.0f} MB of headroom."
        )
    elif vram_free_mb > 0 and estimated_total_mb <= hybrid_target_mb:
        tier = "hybrid_gpu_ram"
        label = "Hybrid GPU + RAM - partial offload"
        score = 60.0 + 15.0 * (1.0 - estimated_total_mb / hybrid_target_mb)
        reason = (
            f"Needs {estimated_total_mb:,.0f} MB, above the {gpu_target_mb:,.0f} MB "
            f"GPU target, but fits in the {hybrid_target_mb:,.0f} MB combined "
            "GPU and RAM budget with some layers offloaded."
        )
    elif estimated_total_mb <= total_available_mb:
        tier = "cpu_tight"
        label = "CPU tight - little headroom"
        score = 30.0 + 15.0 * (1.0 - estimated_total_mb / total_available_mb)
        reason = (
            f"Needs {estimated_total_mb:,.0f} MB of at most "
            f"{total_available_mb:,.0f} MB available, leaving little headroom; "
            "expect slow CPU-heavy inference."
        )
    else:
        tier = "wont_fit"
        label = "Won't fit - exceeds available memory"
        over_ratio = (estimated_total_mb - total_available_mb) / max(
            total_available_mb, 1.0
        )
        score = 25.0 - over_ratio * 100.0
        reason = (
            f"Needs {estimated_total_mb:,.0f} MB but only "
            f"{total_available_mb:,.0f} MB is available, exceeding the "
            "combined GPU and RAM budget."
        )

    score = round(max(0.0, min(100.0, score)), 1)
    if prefer_tools and tool_capable is False:
        score = round(max(0.0, score - 15.0), 1)
        reason += " Tool use is not confirmed for this model."
    return tier, label, score, reason


def _size_bytes_from_params(params: str | None, quantization: str | None) -> int | None:
    match = _SIZE_PARAM_RE.search(params or "")
    if match is None:
        return None
    count = float(match.group(1))
    scale = 1_000_000_000 if match.group(2).upper() == "B" else 1_000_000
    bits = _BITS_PER_PARAM.get((quantization or "").upper(), 4.5)
    return int(count * scale * bits / 8)


def _estimate_from_size(model: DiscoveredModel) -> tuple[float, float]:
    """Return estimated VRAM and total memory in MB from on-disk size."""
    size_bytes = model.size_bytes or _size_bytes_from_params(
        model.params, model.quantization
    )
    weights_mb = max(0.0, (size_bytes or 0) / _MB)
    return weights_mb, round(weights_mb * 1.1, 2)


async def _get_lms_estimate(
    model_key: str,
) -> tuple[float | None, float | None, str | None] | None:
    """Query LM Studio for a cached memory estimate, or None when unavailable."""
    now = time.monotonic()
    cached = _estimate_cache.get(model_key)
    if cached is not None and now - cached[0] < _ESTIMATE_CACHE_TTL_SEC:
        return cached[1]
    try:
        output = await run_lms(
            "load",
            validate_model_key(model_key),
            "--estimate-only",
            timeout_sec=_ESTIMATE_TIMEOUT_SEC,
        )
    except (OSError, RuntimeError, ValueError, asyncio.TimeoutError) as exc:
        logger.debug("LM Studio estimate unavailable for %s: %s", model_key, exc)
        return None
    estimate = parse_lms_estimate(output)
    if estimate == (None, None, None):
        return None
    _estimate_cache[model_key] = (now, estimate)
    if len(_estimate_cache) > _ESTIMATE_CACHE_MAX:
        for stale_key in list(_estimate_cache)[: len(_estimate_cache) - _ESTIMATE_CACHE_MAX]:
            del _estimate_cache[stale_key]
    return estimate


async def get_installed_model_fit() -> InstalledFitResponse:
    """Rank all installed non-embedding models by hardware fit."""
    snapshot = await asyncio.to_thread(get_hardware_snapshot)
    budget = compute_hardware_budget(snapshot)
    models, _statuses = await discover_all_models(include_embeddings=False)

    # Estimates are independent CLI calls; run them concurrently with a cap.
    semaphore = asyncio.Semaphore(4)

    async def fetch_estimate(key: str) -> tuple[str, Any]:
        async with semaphore:
            return key, await _get_lms_estimate(key)

    estimate_keys = [
        model.model_key
        for model in models
        if model.provider == "lmstudio" and model.model_key
    ]
    estimates = dict(
        await asyncio.gather(*(fetch_estimate(key) for key in estimate_keys))
    )

    recommendations: list[InstalledModelFit] = []
    for model in models:
        estimate_source: Literal["lms_estimate", "size_heuristic"] = "size_heuristic"
        vram_mb, total_mb = _estimate_from_size(model)
        if model.provider == "lmstudio" and model.model_key:
            estimate = estimates.get(model.model_key)
            if estimate is not None:
                estimate_vram, estimate_total, _verdict = estimate
                vram_mb = estimate_vram if estimate_vram is not None else (
                    estimate_total if estimate_total is not None else 0.0
                )
                total_mb = estimate_total if estimate_total is not None else vram_mb
                estimate_source = "lms_estimate"

        fit_tier, fit_label, fit_score, fit_reason = classify_fit(total_mb, budget)
        prefix = (
            "LM Studio estimate: "
            if estimate_source == "lms_estimate"
            else "Estimated from model size: "
        )
        recommendations.append(
            InstalledModelFit(
                model_id=model.id,
                provider=model.provider,
                model_key=model.model_key,
                display_name=model.display_name,
                params=model.params,
                quantization=model.quantization,
                size_gb=round((model.size_bytes or 0) / _GB, 2),
                estimated_vram_mb=round(vram_mb, 1),
                estimated_total_mb=round(total_mb, 1),
                fit_tier=fit_tier,
                fit_label=fit_label,
                fit_score=fit_score,
                trained_for_tool_use=model.trained_for_tool_use,
                max_context_length=model.max_context_length,
                estimate_source=estimate_source,
                reason=f"{prefix}{fit_reason}",
            )
        )

    recommendations.sort(key=lambda item: item.fit_score, reverse=True)
    return InstalledFitResponse(
        hardware=snapshot, budget=budget, recommendations=recommendations
    )


def _search_term(query: str, use_case: str) -> str:
    if use_case == "all":
        return query or "gguf"
    preset = _USE_CASE_QUERIES.get(use_case)
    return preset if preset is not None else (query or "gguf")


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _extract_quants(siblings: Any) -> list[str]:
    quants: list[str] = []
    if not isinstance(siblings, list):
        return quants
    for entry in siblings:
        filename = (
            entry.get("rfilename")
            if isinstance(entry, Mapping)
            else str(entry)
        ) or ""
        for match in _QUANT_RE.finditer(str(filename)):
            quant = match.group(1).upper()
            if quant not in quants:
                quants.append(quant)
    return quants


def _recommended_quant(quants: list[str]) -> str | None:
    for preferred in _QUANT_PREFERENCE:
        if preferred in quants:
            return preferred
    return next((quant for quant in quants if quant.startswith("IQ4")), None) or (
        quants[0] if quants else None
    )


def _quant_scale(quant: str | None) -> float:
    upper = (quant or "").upper()
    return next(
        (scale for prefix, scale in _QUANT_SCALE.items() if upper.startswith(prefix)),
        1.0,
    )


def _extract_param_billions(repo_id: str, siblings: Any) -> float | None:
    sources = [repo_id]
    if isinstance(siblings, list):
        for entry in siblings:
            filename = entry.get("rfilename") if isinstance(entry, Mapping) else entry
            if filename is not None:
                sources.append(str(filename))
    for source in sources:
        match = _PARAM_RE.search(source)
        if match is not None:
            return float(match.group(1))
    return None


def _estimate_size_gb(params_billions: float | None, quant: str | None) -> float | None:
    if params_billions is None:
        return None
    return round(params_billions * _Q4_GB_PER_BILLION * _quant_scale(quant), 2)


def _model_name(repo_id: str) -> str:
    name = repo_id.rsplit("/", 1)[-1]
    return re.sub(r"-?gguf$", "", name, flags=re.IGNORECASE)


def _tool_calling_likely(repo_id: str, tags: list[str]) -> bool:
    haystack = f"{repo_id} {' '.join(tags)}".lower()
    return any(
        token in haystack
        for token in ("tool", "function-call", "function_call", "coder")
    )


async def search_downloadable_models(
    query: str = "",
    use_case: str = "all",
    limit: int = 15,
) -> FinderSearchResponse:
    """Search Hugging Face GGUF models and score each against live hardware."""
    snapshot = await asyncio.to_thread(get_hardware_snapshot)
    budget = compute_hardware_budget(snapshot)
    safe_limit = max(1, min(limit, 50))
    payload: list[dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(base_url=_HF_BASE_URL, timeout=10.0) as client:
            response = await client.get(
                "/api/models",
                params={
                    "search": _search_term(query, use_case),
                    "filter": "gguf",
                    "sort": "downloads",
                    "direction": "-1",
                    "limit": safe_limit,
                    "full": "true",
                },
            )
            response.raise_for_status()
            data = response.json()
            if isinstance(data, list):
                payload = [entry for entry in data if isinstance(entry, Mapping)]
    except (httpx.HTTPError, ValueError, OSError) as exc:
        logger.warning("Hugging Face model search failed: %s", exc)
        return FinderSearchResponse(
            query=query,
            use_case=use_case,
            hardware=snapshot,
            budget=budget,
            results=[],
        )

    results: list[FinderSearchResult] = []
    for entry in payload:
        repo_id = str(entry.get("id") or entry.get("modelId") or "").strip()
        if not repo_id:
            continue
        siblings = entry.get("siblings") or []
        quants = _extract_quants(siblings)
        quant = _recommended_quant(quants)
        size_gb = _estimate_size_gb(_extract_param_billions(repo_id, siblings), quant)
        tags = [
            str(tag)
            for tag in (entry.get("tags") or [])
            if isinstance(tag, (str, int))
        ][:10]
        tool_calling_likely = _tool_calling_likely(repo_id, tags)
        if size_gb is None:
            fit_tier: FitTier = "wont_fit"
            fit_label = "Won't fit - size unknown"
            fit_score = 0.0
            reason = (
                "GGUF size could not be estimated from the repo name or files; "
                "check the file size before downloading."
            )
        else:
            fit_tier, fit_label, fit_score, reason = classify_fit(
                size_gb * 1024,
                budget,
                prefer_tools=use_case == "tool_calling",
                tool_capable=tool_calling_likely,
            )
        results.append(
            FinderSearchResult(
                repo_id=repo_id,
                model_name=_model_name(repo_id),
                author=repo_id.split("/", 1)[0] if "/" in repo_id else None,
                downloads=_as_int(entry.get("downloads")),
                likes=_as_int(entry.get("likes")),
                recommended_quant=quant,
                estimated_size_gb=size_gb,
                fit_tier=fit_tier,
                fit_label=fit_label,
                fit_score=fit_score,
                tool_calling_likely=tool_calling_likely,
                tags=tags,
                lms_install_command=f"lms get {repo_id} --gguf -y",
                reason=reason,
            )
        )

    results.sort(
        key=lambda result: (result.fit_score, result.downloads, result.likes),
        reverse=True,
    )
    return FinderSearchResponse(
        query=query,
        use_case=use_case,
        hardware=snapshot,
        budget=budget,
        results=results[:safe_limit],
    )


async def _create_install_process(target: str) -> asyncio.subprocess.Process:
    kwargs: dict[str, Any] = {}
    if _SUBPROCESS_FLAGS:
        kwargs["creationflags"] = _SUBPROCESS_FLAGS
    return await asyncio.create_subprocess_exec(
        settings.lms_cli_path,
        "get",
        target,
        "--gguf",
        "-y",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        **kwargs,
    )


class InstallJobManager:
    """Track background `lms get` downloads with a bounded output tail."""

    def __init__(
        self,
        timeout_sec: float = _INSTALL_TIMEOUT_SEC,
        tail_lines: int = _TAIL_LINES,
    ) -> None:
        self.timeout_sec = timeout_sec
        self.tail_lines = tail_lines
        self._jobs: dict[str, FinderInstallJob] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def start_install(self, target: str) -> FinderInstallJob:
        """Start one install subprocess and return its initial job snapshot."""
        if not _TARGET_RE.fullmatch(target):
            raise ValueError("Invalid LM Studio model target")
        job_id = uuid.uuid4().hex
        job = FinderInstallJob(
            job_id=job_id,
            provider="lmstudio",
            target=target,
            status="downloading",
            command=f"lms get {target} --gguf -y",
            output_tail=[],
        )
        self._jobs[job_id] = job
        self._tasks[job_id] = asyncio.create_task(self._run(job_id, target))
        if len(self._jobs) > _MAX_TRACKED_JOBS:
            for stale_id in list(self._jobs)[: len(self._jobs) - _MAX_TRACKED_JOBS]:
                task = self._tasks.pop(stale_id, None)
                if task is not None and not task.done():
                    task.cancel()
                self._jobs.pop(stale_id, None)
        return job.model_copy(deep=True)

    def get_job(self, job_id: str) -> FinderInstallJob | None:
        """Return an immutable snapshot of a tracked job, or None if unknown."""
        job = self._jobs.get(job_id)
        return job.model_copy(deep=True) if job is not None else None

    async def _stream(self, job: FinderInstallJob, process: Any) -> int:
        tail: deque[str] = deque(maxlen=self.tail_lines)
        assert process.stdout is not None
        while True:
            line = await process.stdout.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").rstrip()
            if text:
                tail.append(text)
                job.output_tail = list(tail)
        return await process.wait()

    async def _run(self, job_id: str, target: str) -> None:
        job = self._jobs[job_id]
        try:
            process = await _create_install_process(target)
        except (OSError, RuntimeError, ValueError) as exc:
            job.status = "failed"
            job.error = f"Could not start lms get: {exc}"
            return
        try:
            returncode = await asyncio.wait_for(
                self._stream(job, process), timeout=self.timeout_sec
            )
        except asyncio.TimeoutError:
            with suppress(ProcessLookupError):
                process.kill()
            with suppress(asyncio.TimeoutError):
                await process.wait()
            job.status = "failed"
            job.error = f"Install timed out after {int(self.timeout_sec)} seconds."
            return
        except (OSError, RuntimeError) as exc:
            job.status = "failed"
            job.error = f"Install failed: {exc}"
            return

        if returncode == 0:
            job.status = "completed"
            job.error = None
        else:
            job.status = "failed"
            last_line = job.output_tail[-1] if job.output_tail else "no output"
            job.error = f"lms get exited with code {returncode}: {last_line}"

    async def wait_for_job(self, job_id: str) -> FinderInstallJob | None:
        """Await a tracked job's subprocess and return the final snapshot."""
        task = self._tasks.get(job_id)
        if task is None:
            return None
        # Cancellation of the waiting caller must propagate; job failures are
        # recorded in job.status by _run() itself.
        await task
        return self.get_job(job_id)


install_job_manager = InstallJobManager()
