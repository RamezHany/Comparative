"""Real host hardware telemetry from psutil and nvidia-smi."""

from __future__ import annotations

import asyncio
import logging
import subprocess
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime

import psutil

from app.db import Database
from app.schemas import HardwareSnapshot

logger = logging.getLogger(__name__)

_MB = 1024 * 1024
_NVIDIA_QUERY = (
    "name,memory.total,memory.used,utilization.gpu,temperature.gpu"
)
_NVIDIA_FORMAT = "csv,noheader,nounits"
_SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# psutil needs one prior call before cpu_percent(interval=None) yields a real value.
psutil.cpu_percent(interval=None)


@dataclass(frozen=True)
class _GpuMetrics:
    name: str | None
    vram_total_mb: float | None
    vram_used_mb: float | None
    gpu_util_percent: float | None
    gpu_temp_c: float | None


def _as_float(value: str) -> float | None:
    """Convert an nvidia-smi CSV cell to a float, mapping missing values to None."""
    text = value.strip()
    if not text or text.upper() == "N/A":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def query_nvidia_gpu() -> _GpuMetrics | None:
    """Query the first NVIDIA GPU, returning None when it is absent or unreachable."""
    try:
        completed = subprocess.run(
            [
                "nvidia-smi",
                f"--query-gpu={_NVIDIA_QUERY}",
                f"--format={_NVIDIA_FORMAT}",
            ],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
            creationflags=_SUBPROCESS_FLAGS,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    first_line = next(
        (line.strip() for line in completed.stdout.splitlines() if line.strip()), ""
    )
    if not first_line:
        return None
    columns = [column.strip() for column in first_line.split(",")]
    if len(columns) < 5:
        return None
    return _GpuMetrics(
        name=columns[0] or None,
        vram_total_mb=_as_float(columns[1]),
        vram_used_mb=_as_float(columns[2]),
        gpu_util_percent=_as_float(columns[3]),
        gpu_temp_c=_as_float(columns[4]),
    )


def get_hardware_snapshot() -> HardwareSnapshot:
    """Collect a single CPU, RAM, and GPU snapshot without raising on GPU failures."""
    memory = psutil.virtual_memory()
    cpu_freq = psutil.cpu_freq()
    gpu = query_nvidia_gpu()
    vram_total = gpu.vram_total_mb if gpu else None
    vram_used = gpu.vram_used_mb if gpu else None
    vram_percent = None
    if vram_total and vram_total > 0 and vram_used is not None:
        vram_percent = round(vram_used / vram_total * 100.0, 2)

    return HardwareSnapshot(
        timestamp=datetime.now().astimezone().isoformat(),
        cpu_percent=round(float(psutil.cpu_percent(interval=None)), 2),
        cpu_freq_mhz=round(float(cpu_freq.current), 2) if cpu_freq else None,
        cpu_cores=psutil.cpu_count(logical=True) or 1,
        ram_total_mb=round(memory.total / _MB, 2),
        ram_used_mb=round(memory.used / _MB, 2),
        ram_available_mb=round(memory.available / _MB, 2),
        ram_percent=round(float(memory.percent), 2),
        gpu_available=gpu is not None,
        gpu_name=gpu.name if gpu else None,
        vram_total_mb=vram_total,
        vram_used_mb=vram_used,
        vram_percent=vram_percent,
        gpu_util_percent=gpu.gpu_util_percent if gpu else None,
        gpu_temp_c=gpu.gpu_temp_c if gpu else None,
    )


class HardwareSampler:
    """Background sampler that records snapshots and summarizes peak/average usage."""

    def __init__(
        self,
        interval_sec: float = 0.5,
        *,
        database: Database | None = None,
        run_id: str | None = None,
        model_id: str | None = None,
        task_id: str | None = None,
    ) -> None:
        if interval_sec <= 0:
            raise ValueError("interval_sec must be positive")
        self.interval_sec = interval_sec
        self.database = database
        self.run_id = run_id
        self.model_id = model_id
        self.task_id = task_id
        self.samples: list[HardwareSnapshot] = []
        self._task: asyncio.Task[None] | None = None

    def sample(self) -> HardwareSnapshot:
        """Take a snapshot immediately and append it to the sample list."""
        snapshot = get_hardware_snapshot()
        self.samples.append(snapshot)
        if self.database is not None and self.run_id is not None and self.model_id is not None:
            with suppress(RuntimeError):
                asyncio.get_running_loop().create_task(self._record(snapshot))
        return snapshot

    async def _record(self, snapshot: HardwareSnapshot) -> None:
        try:
            await self.database.insert_telemetry_sample(
                {
                    "run_id": self.run_id,
                    "model_id": self.model_id,
                    "task_id": self.task_id,
                    "timestamp": snapshot.timestamp,
                    "cpu_percent": snapshot.cpu_percent,
                    "ram_used_mb": snapshot.ram_used_mb,
                    "vram_used_mb": snapshot.vram_used_mb,
                    "gpu_util_percent": snapshot.gpu_util_percent,
                    "gpu_temp_c": snapshot.gpu_temp_c,
                }
            )
        except Exception:  # Telemetry must never abort a benchmark task.
            logger.debug("Could not record a telemetry sample", exc_info=True)

    async def _run(self) -> None:
        while True:
            self.sample()
            await asyncio.sleep(self.interval_sec)

    def start(self) -> None:
        """Start sampling in the background; repeated calls are ignored."""
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> list[HardwareSnapshot]:
        """Stop sampling and return every snapshot collected so far."""
        if self._task is not None and not self._task.done():
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
        self._task = None
        return self.samples

    def summary(self) -> dict[str, float]:
        """Return peak VRAM/RAM and average CPU/GPU utilization across samples."""
        if not self.samples:
            return {
                "peak_vram_mb": 0.0,
                "peak_ram_mb": 0.0,
                "avg_cpu_percent": 0.0,
                "avg_gpu_util_percent": 0.0,
            }
        count = len(self.samples)
        return {
            "peak_vram_mb": max(
                (sample.vram_used_mb or 0.0) for sample in self.samples
            ),
            "peak_ram_mb": max(sample.ram_used_mb for sample in self.samples),
            "avg_cpu_percent": sum(sample.cpu_percent for sample in self.samples) / count,
            "avg_gpu_util_percent": sum(
                (sample.gpu_util_percent or 0.0) for sample in self.samples
            )
            / count,
        }

    async def __aenter__(self) -> HardwareSampler:
        self.start()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.stop()
