"""Async SQLite persistence for benchmark runs, task results, and telemetry."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Mapping
import uuid

import aiosqlite

from app.config import settings

# Identifies this process so a restarting worker never interrupts another
# worker's active run.
WORKER_ID = uuid.uuid4().hex
_MAX_RUN_LIST = 100
_BUSY_TIMEOUT_MS = 5000

RUN_COLUMNS = (
    "worker_id",
    "id",
    "created_at",
    "finished_at",
    "status",
    "mode",
    "execution_provider",
    "session_name",
    "selected_models_json",
    "selected_suites_json",
    "selected_tasks_json",
    "summary_json",
    "error",
)

TASK_RESULT_COLUMNS = (
    "run_id",
    "model_id",
    "provider",
    "model_key",
    "suite_id",
    "task_id",
    "task_title",
    "category",
    "status",
    "score",
    "max_score",
    "passed",
    "load_time_ms",
    "ttft_ms",
    "duration_ms",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "tokens_per_sec",
    "peak_ram_mb",
    "peak_vram_mb",
    "avg_cpu_percent",
    "avg_gpu_util_percent",
    "raw_output",
    "tool_trace_json",
    "score_breakdown_json",
    "error",
    "created_at",
)

TELEMETRY_COLUMNS = (
    "run_id",
    "model_id",
    "task_id",
    "timestamp",
    "cpu_percent",
    "ram_used_mb",
    "vram_used_mb",
    "gpu_util_percent",
    "gpu_temp_c",
)

RUN_EVENT_COLUMNS = ("run_id", "event", "timestamp", "data_json")

UPDATABLE_RUN_FIELDS = frozenset(RUN_COLUMNS) - {"id"}

_CREATE_RUNS = """
CREATE TABLE IF NOT EXISTS benchmark_runs (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    mode TEXT NOT NULL,
    execution_provider TEXT NOT NULL DEFAULT 'native',
    session_name TEXT NOT NULL DEFAULT '',
    selected_models_json TEXT NOT NULL,
    selected_suites_json TEXT NOT NULL,
    selected_tasks_json TEXT NOT NULL DEFAULT '[]',
    summary_json TEXT,
    error TEXT,
    worker_id TEXT
)
"""

_CREATE_TASK_RESULTS = """
CREATE TABLE IF NOT EXISTS task_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    model_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    model_key TEXT NOT NULL,
    suite_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    task_title TEXT,
    category TEXT,
    status TEXT NOT NULL,
    score REAL,
    max_score REAL,
    passed INTEGER NOT NULL DEFAULT 0,
    load_time_ms REAL,
    ttft_ms REAL,
    duration_ms REAL,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    tokens_per_sec REAL,
    peak_ram_mb REAL,
    peak_vram_mb REAL,
    avg_cpu_percent REAL,
    avg_gpu_util_percent REAL,
    raw_output TEXT,
    tool_trace_json TEXT,
    score_breakdown_json TEXT,
    error TEXT,
    created_at TEXT NOT NULL
)
"""

_CREATE_TELEMETRY = """
CREATE TABLE IF NOT EXISTS telemetry_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    model_id TEXT NOT NULL,
    task_id TEXT,
    timestamp TEXT NOT NULL,
    cpu_percent REAL,
    ram_used_mb REAL,
    vram_used_mb REAL,
    gpu_util_percent REAL,
    gpu_temp_c REAL
)
"""

_CREATE_RUN_EVENTS = """
CREATE TABLE IF NOT EXISTS run_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    event TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    data_json TEXT NOT NULL
)
"""

_CREATE_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_task_results_run_id ON task_results(run_id)",
    "CREATE INDEX IF NOT EXISTS idx_telemetry_run_id ON telemetry_samples(run_id)",
    "CREATE INDEX IF NOT EXISTS idx_run_events_run_id ON run_events(run_id)",
)


class Database:
    """Owns a single SQLite file and exposes awaitable CRUD helpers."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[aiosqlite.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.db_path) as connection:
            connection.row_factory = aiosqlite.Row
            await connection.execute("PRAGMA journal_mode=WAL")
            await connection.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}")
            await connection.execute("PRAGMA synchronous=NORMAL")
            yield connection

    async def init_db(self) -> None:
        """Create the parent directory and all tables if they do not exist."""
        async with self._connect() as connection:
            await connection.execute(_CREATE_RUNS)
            await connection.execute(_CREATE_TASK_RESULTS)
            await connection.execute(_CREATE_TELEMETRY)
            await connection.execute(_CREATE_RUN_EVENTS)
            columns = await connection.execute("PRAGMA table_info(benchmark_runs)")
            existing = {str(row[1]) for row in await columns.fetchall()}
            if "selected_tasks_json" not in existing:
                await connection.execute(
                    "ALTER TABLE benchmark_runs "
                    "ADD COLUMN selected_tasks_json TEXT NOT NULL DEFAULT '[]'"
                )
            if "worker_id" not in existing:
                await connection.execute(
                    "ALTER TABLE benchmark_runs ADD COLUMN worker_id TEXT"
                )
            if "execution_provider" not in existing:
                await connection.execute(
                    "ALTER TABLE benchmark_runs "
                    "ADD COLUMN execution_provider TEXT NOT NULL DEFAULT 'native'"
                )
            if "session_name" not in existing:
                await connection.execute(
                    "ALTER TABLE benchmark_runs "
                    "ADD COLUMN session_name TEXT NOT NULL DEFAULT ''"
                )
            for statement in _CREATE_INDEXES:
                await connection.execute(statement)
            await connection.commit()

    async def create_run(
        self,
        *,
        run_id: str,
        created_at: str,
        status: str,
        mode: str,
        execution_provider: str = "native",
        session_name: str = "",
        selected_models_json: str,
        selected_suites_json: str,
        selected_tasks_json: str = "[]",
        summary_json: str | None = None,
        error: str | None = None,
        worker_id: str | None = None,
    ) -> str:
        """Insert a new benchmark run and return its identifier."""
        values = (
            worker_id,
            run_id,
            created_at,
            None,
            status,
            mode,
            execution_provider,
            session_name,
            selected_models_json,
            selected_suites_json,
            selected_tasks_json,
            summary_json,
            error,
        )
        placeholders = ", ".join("?" for _ in RUN_COLUMNS)
        async with self._connect() as connection:
            await connection.execute(
                f"INSERT INTO benchmark_runs ({', '.join(RUN_COLUMNS)}) VALUES ({placeholders})",
                values,
            )
            await connection.commit()
        return run_id

    async def update_run(self, run_id: str, **fields: Any) -> bool:
        """Update whitelisted run columns; return True when a row was updated."""
        unknown = set(fields) - UPDATABLE_RUN_FIELDS
        if unknown:
            raise ValueError(f"Unknown benchmark run fields: {', '.join(sorted(unknown))}")
        if not fields:
            return False
        assignments = ", ".join(f"{name} = ?" for name in fields)
        async with self._connect() as connection:
            cursor = await connection.execute(
                f"UPDATE benchmark_runs SET {assignments} WHERE id = ?",
                (*fields.values(), run_id),
            )
            await connection.commit()
            return cursor.rowcount > 0

    async def insert_task_result(self, result: Mapping[str, Any]) -> int:
        """Insert one task result and return the generated row identifier."""
        missing = set(TASK_RESULT_COLUMNS) - set(result)
        if missing:
            raise ValueError(f"Missing task result fields: {', '.join(sorted(missing))}")
        values = tuple(result[column] for column in TASK_RESULT_COLUMNS)
        placeholders = ", ".join("?" for _ in TASK_RESULT_COLUMNS)
        async with self._connect() as connection:
            cursor = await connection.execute(
                f"INSERT INTO task_results ({', '.join(TASK_RESULT_COLUMNS)}) VALUES ({placeholders})",
                values,
            )
            await connection.commit()
            return int(cursor.lastrowid or 0)

    async def insert_telemetry_sample(self, sample: Mapping[str, Any]) -> int:
        """Insert one telemetry sample and return the generated row identifier."""
        missing = set(TELEMETRY_COLUMNS) - set(sample)
        if missing:
            raise ValueError(f"Missing telemetry fields: {', '.join(sorted(missing))}")
        values = tuple(sample[column] for column in TELEMETRY_COLUMNS)
        placeholders = ", ".join("?" for _ in TELEMETRY_COLUMNS)
        async with self._connect() as connection:
            cursor = await connection.execute(
                f"INSERT INTO telemetry_samples ({', '.join(TELEMETRY_COLUMNS)}) VALUES ({placeholders})",
                values,
            )
            await connection.commit()
            return int(cursor.lastrowid or 0)

    async def get_run(self, run_id: str) -> dict[str, Any] | None:
        """Return a single run as a dictionary, or None when it does not exist."""
        async with self._connect() as connection:
            cursor = await connection.execute(
                "SELECT * FROM benchmark_runs WHERE id = ?", (run_id,)
            )
            row = await cursor.fetchone()
            return dict(row) if row is not None else None

    async def list_runs(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return the most recent benchmark runs, newest first, with a hard cap."""
        limit = max(1, min(int(limit), _MAX_RUN_LIST))
        async with self._connect() as connection:
            cursor = await connection.execute(
                "SELECT * FROM benchmark_runs ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (limit,),
            )
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]

    async def get_run_task_results(self, run_id: str) -> list[dict[str, Any]]:
        """Return all task results belonging to a run in insertion order."""
        async with self._connect() as connection:
            cursor = await connection.execute(
                "SELECT * FROM task_results WHERE run_id = ? ORDER BY id", (run_id,)
            )
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]

    async def get_run_telemetry(
        self,
        run_id: str,
        *,
        model_id: str | None = None,
        task_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return telemetry for a run, optionally filtered by model and task."""
        query = "SELECT * FROM telemetry_samples WHERE run_id = ?"
        parameters: list[Any] = [run_id]
        if model_id is not None:
            query += " AND model_id = ?"
            parameters.append(model_id)
        if task_id is not None:
            query += " AND task_id = ?"
            parameters.append(task_id)
        query += " ORDER BY id"
        async with self._connect() as connection:
            cursor = await connection.execute(query, parameters)
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]

    async def insert_run_event(
        self, run_id: str, event: str, timestamp: str, data_json: str
    ) -> int:
        """Persist one progress event and return the generated row identifier."""
        values = (run_id, event, timestamp, data_json)
        placeholders = ", ".join("?" for _ in RUN_EVENT_COLUMNS)
        async with self._connect() as connection:
            cursor = await connection.execute(
                f"INSERT INTO run_events ({', '.join(RUN_EVENT_COLUMNS)}) VALUES ({placeholders})",
                values,
            )
            await connection.commit()
            return int(cursor.lastrowid or 0)

    async def get_run_events(self, run_id: str) -> list[dict[str, Any]]:
        """Return all persisted progress events for a run in emission order."""
        async with self._connect() as connection:
            cursor = await connection.execute(
                "SELECT * FROM run_events WHERE run_id = ? ORDER BY id", (run_id,)
            )
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]

    async def mark_stale_running_runs_interrupted(
        self,
        finished_at: str,
        error_msg: str,
        *,
        worker_id: str | None = None,
        stale_before: str | None = None,
    ) -> int:
        """Close orphaned runs without touching another worker's active run."""
        async with self._connect() as connection:
            schema = await connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' "
                "AND name = 'benchmark_runs'"
            )
            if await schema.fetchone() is None:
                return 0
            where = "status = 'running'"
            parameters: list[Any] = [finished_at, error_msg]
            if worker_id is not None:
                where += " AND (worker_id = ?"
                parameters.append(worker_id)
                if stale_before is not None:
                    where += " OR (worker_id IS NULL AND created_at < ?)"
                    parameters.append(stale_before)
                where += ")"
            cursor = await connection.execute(
                "UPDATE benchmark_runs SET status = 'interrupted', finished_at = ?, "
                f"error = ? WHERE {where}",
                parameters,
            )
            await connection.commit()
            return int(cursor.rowcount)


db = Database(settings.db_path)


async def init_db() -> None:
    """Initialize the process-wide database used by the API."""
    await db.init_db()
