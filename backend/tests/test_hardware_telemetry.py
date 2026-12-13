"""Regression tests for GPU parsing, backends and non-blocking sampling."""

from __future__ import annotations

import asyncio
import subprocess
import threading
from typing import Any

import pytest

from app.services import hardware


def test_nvidia_csv_parses_quoted_names_and_all_gpus(monkeypatch: Any) -> None:
    stdout = (
        '"NVIDIA A100, 80GB",81920,1024,35,61\n'
        '"NVIDIA A100, 80GB",81920,2048,72,74\n'
    )

    def fake_run(*_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 0, stdout, "")

    monkeypatch.setattr(hardware.subprocess, "run", fake_run)
    metrics = hardware.query_nvidia_gpu()
    assert metrics is not None
    assert metrics.backend == "nvidia"
    assert metrics.name == "NVIDIA A100, 80GB; NVIDIA A100, 80GB"
    assert metrics.vram_total_mb == 163840
    assert metrics.vram_used_mb == 3072
    assert metrics.gpu_util_percent == 72
    assert metrics.gpu_temp_c == 74


def test_apple_gpu_reports_memory_from_system_profiler(monkeypatch: Any) -> None:
    stdout = (
        '{"SPDisplaysDataType": [{"sppci_model": "Apple M2 Pro", '
        '"spdisplays_vram": "16 GB"}]}'
    )

    def fake_run(*_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 0, stdout, "")

    monkeypatch.setattr(hardware.sys, "platform", "darwin")
    monkeypatch.setattr(hardware.subprocess, "run", fake_run)
    metrics = hardware.query_apple_gpu()
    assert metrics is not None
    assert metrics.backend == "apple"
    assert metrics.name == "Apple M2 Pro"
    assert metrics.vram_total_mb == 16384


def test_unsupported_platform_has_no_gpu_metrics(monkeypatch: Any) -> None:
    monkeypatch.setattr(hardware.sys, "platform", "linux")

    def missing(*_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 1, "", "not found")

    monkeypatch.setattr(hardware.subprocess, "run", missing)
    assert hardware.query_gpu() is None
    snapshot = hardware.get_hardware_snapshot()
    assert snapshot.gpu_backend == "unsupported"
    assert snapshot.gpu_available is False


@pytest.mark.asyncio
async def test_sampler_offloads_sampling_from_event_loop(monkeypatch: Any) -> None:
    loop_thread = threading.get_ident()
    sampled_on: list[int] = []

    def fake_snapshot() -> hardware.HardwareSnapshot:
        sampled_on.append(threading.get_ident())
        return _minimal_snapshot()

    monkeypatch.setattr(hardware, "get_hardware_snapshot", fake_snapshot)
    sampler = hardware.HardwareSampler(interval_sec=0.01)
    sampler.start()
    await asyncio.sleep(0.03)
    await sampler.stop()
    assert sampled_on
    assert all(thread_id != loop_thread for thread_id in sampled_on)


def _minimal_snapshot() -> hardware.HardwareSnapshot:
    from app.schemas import HardwareSnapshot

    return HardwareSnapshot(
        timestamp="2026-12-13T00:00:00+00:00",
        cpu_percent=0.0,
        cpu_cores=1,
        ram_total_mb=1024,
        ram_used_mb=0,
        ram_available_mb=1024,
        ram_percent=0.0,
    )
