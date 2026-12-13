"""Regression tests for SQLite durability, bounded state and run recovery."""

from __future__ import annotations

import asyncio
import sqlite3
from collections import defaultdict
from typing import Any

import pytest
from pydantic import ValidationError

from app.benchmarks.runner import BenchmarkRunner
from app.db import WORKER_ID, Database
from app.schemas import LoginRequest
from app.services import finder, hardware


@pytest.mark.asyncio
async def test_database_uses_wal_and_busy_timeout(tmp_path: Any) -> None:
    database = Database(tmp_path / "wal.db")
    await database.init_db()
    connection = sqlite3.connect(database.db_path)
    try:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    finally:
        connection.close()


@pytest.mark.asyncio
async def test_negative_run_limit_is_clamped(tmp_path: Any) -> None:
    database = Database(tmp_path / "limit.db")
    await database.init_db()
    for index in range(5):
        await database.create_run(
            run_id=f"run-{index}",
            created_at=f"2026-12-13T00:00:0{index}+00:00",
            status="completed",
            mode="full",
            selected_models_json="[]",
            selected_suites_json="[]",
        )
    assert len(await database.list_runs(-5)) == 1
    assert len(await database.list_runs(1000)) == 5


@pytest.mark.asyncio
async def test_worker_recovery_does_not_clobber_other_worker(tmp_path: Any) -> None:
    database = Database(tmp_path / "workers.db")
    await database.init_db()
    for run_id, worker in (("mine", "worker-a"), ("theirs", "worker-b")):
        await database.create_run(
            run_id=run_id,
            created_at="2026-12-13T00:00:00+00:00",
            status="running",
            mode="full",
            selected_models_json="[]",
            selected_suites_json="[]",
            worker_id=worker,
        )
    await database.mark_stale_running_runs_interrupted(
        finished_at="2026-12-13T01:00:00+00:00",
        error_msg="restart",
        worker_id="worker-b",
        stale_before="2026-12-13T00:30:00+00:00",
    )
    assert (await database.get_run("mine"))["status"] == "running"
    assert (await database.get_run("theirs"))["status"] == "interrupted"
    await database.mark_stale_running_runs_interrupted(
        finished_at="2026-12-13T01:00:00+00:00",
        error_msg="restart",
        worker_id="worker-a",
    )
    assert (await database.get_run("mine"))["status"] == "interrupted"


@pytest.mark.asyncio
async def test_concurrent_telemetry_writes_all_persist(tmp_path: Any) -> None:
    database = Database(tmp_path / "telemetry.db")
    await database.init_db()
    await database.create_run(
        run_id="run",
        created_at="2026-12-13T00:00:00+00:00",
        status="running",
        mode="full",
        selected_models_json="[]",
        selected_suites_json="[]",
    )

    async def insert(index: int) -> None:
        await database.insert_telemetry_sample(
            {
                "run_id": "run",
                "model_id": "ollama:llama3.1:8b",
                "task_id": None,
                "timestamp": f"2026-12-13T00:00:{index:02d}+00:00",
                "cpu_percent": float(index),
                "ram_used_mb": 100.0,
                "vram_used_mb": 0,
                "gpu_util_percent": 0,
                "gpu_temp_c": 0,
            }
        )

    await asyncio.gather(*(insert(index) for index in range(20)))
    assert len(await database.get_run_telemetry("run")) == 20


@pytest.mark.asyncio
async def test_runner_history_is_bounded(tmp_path: Any) -> None:
    class FakeDatabase:
        async def insert_run_event(self, **_kwargs: Any) -> int:
            return 1

    runner = BenchmarkRunner(database=FakeDatabase())  # type: ignore[arg-type]
    runner._history = defaultdict(list, {f"old-{index}": [] for index in range(60)})
    await runner._emit("new", "model_loading", {"model_id": "x"})
    assert len(runner._history) <= 50
    assert runner._history["new"]


@pytest.mark.asyncio
async def test_wait_for_job_propagates_cancellation() -> None:
    manager = finder.InstallJobManager()
    blocker = asyncio.Event()

    async def never_finishes() -> None:
        await blocker.wait()

    task = asyncio.create_task(never_finishes())
    manager._tasks["job"] = task
    waiter = asyncio.create_task(manager.wait_for_job("job"))
    await asyncio.sleep(0)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    task.cancel()


@pytest.mark.asyncio
async def test_sampler_cancels_pending_record_tasks(tmp_path: Any) -> None:
    database = Database(tmp_path / "sampler.db")
    await database.init_db()
    sampler = hardware.HardwareSampler(
        interval_sec=0.01, database=database, run_id="run", model_id="model"
    )
    sampler.sample()
    assert sampler._record_tasks
    await sampler.stop()
    assert not [task for task in sampler._record_tasks if not task.done()]


def test_login_fields_have_max_length() -> None:
    with pytest.raises(ValidationError):
        LoginRequest(username="u" * 300, password="p")
    with pytest.raises(ValidationError):
        LoginRequest(username="u", password="p" * 2000)


def test_worker_id_is_process_scoped() -> None:
    assert WORKER_ID
