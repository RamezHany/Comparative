"""Strictly sequential benchmark execution with live SSE progress events."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

import httpx

from app.benchmarks.advisor import build_report
from app.benchmarks.evaluator import evaluate
from app.benchmarks.exporter import enrich_task_prompts
from app.benchmarks.mcp_tools import ToolEnvironment, build_environment
from app.benchmarks.suites import SUITES, BenchmarkTask, all_tasks, select_tasks
from app.config import settings
from app.db import WORKER_ID, Database, db
from app.schemas import (
    BenchmarkRunDetail,
    BenchmarkRunSummary,
    DiscoveredModel,
    LeaderboardResponse,
)
from app.services.discovery import (
    discover_all_models,
    matches_loaded_key,
    matches_unsloth_key,
    unsloth_headers,
)
from app.services.hardware import HardwareSampler
from app.services.inference import InferenceClient, InferenceResult
from app.services.errors import safe_message
from app.services.lifecycle import ModelLifecycleManager, lifecycle_manager as global_lifecycle

TERMINAL_EVENTS = frozenset({"run_completed", "run_failed", "run_cancelled"})
_MAX_HISTORY_RUNS = 50


class RunConflictError(RuntimeError):
    """Raised when a run is requested while another run is still active."""


@dataclass(frozen=True)
class BenchmarkEvent:
    """One SSE progress event emitted during a benchmark run."""

    event: str
    run_id: str
    timestamp: str
    data: dict[str, Any]

    def to_sse(self) -> str:
        payload = {
            "event": self.event,
            "run_id": self.run_id,
            "timestamp": self.timestamp,
            "data": self.data,
        }
        return (
            f"event: {self.event}\n"
            f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
        )


class BenchmarkRunner:
    """Runs models one at a time and always releases inference memory between them."""

    def __init__(
        self,
        *,
        database: Database | None = None,
        inference: InferenceClient | None = None,
        lifecycle: ModelLifecycleManager | None = None,
        discover: Callable[[], Any] | None = None,
    ) -> None:
        self.database = database or db
        self.inference = inference or InferenceClient()
        self.lifecycle_manager = lifecycle or global_lifecycle
        self.discover = discover or discover_all_models
        self._active_run_id: str | None = None
        self._active_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._history: dict[str, list[BenchmarkEvent]] = defaultdict(list)
        self._subscribers: dict[str, set[asyncio.Queue[BenchmarkEvent | None]]] = (
            defaultdict(set)
        )
        self._cancel_requested: set[str] = set()
        self._environment_factories: dict[str, Callable[[], ToolEnvironment]] = {
            "site_analytics": lambda: build_environment("site_analytics"),
            "multi_tool": lambda: build_environment("multi_tool"),
            "blender_mcp": lambda: build_environment("blender_mcp"),
        }

    @property
    def active_run_id(self) -> str | None:
        return self._active_run_id

    async def start_run(
        self,
        mode: str = "full",
        model_ids: Sequence[str] | None = None,
        suite_ids: Sequence[str] | None = None,
        task_ids: Sequence[str] | None = None,
        execution_provider: str = "native",
        session_name: str | None = None,
    ) -> dict[str, Any]:
        """Create a run, launch it in the background, and return its initial row."""
        if mode not in {"full", "custom"}:
            raise ValueError(f"Unsupported run mode: {mode}")
        if execution_provider not in {"native", "unsloth"}:
            raise ValueError(f"Unsupported execution provider: {execution_provider}")
        selected_suites = list(suite_ids or [])
        unknown_suites = set(selected_suites) - {suite.id for suite in SUITES}
        if unknown_suites:
            raise ValueError(
                f"Unknown suite ids: {', '.join(sorted(unknown_suites))}"
            )
        selected_tasks = list(task_ids or [])
        unknown_tasks = set(selected_tasks) - {task.id for task in all_tasks()}
        if unknown_tasks:
            raise ValueError(f"Unknown task ids: {', '.join(sorted(unknown_tasks))}")
        tasks = select_tasks(selected_suites, selected_tasks)
        async with self._lock:
            if self._active_run_id is not None:
                raise RunConflictError(
                    f"A benchmark run is already active: {self._active_run_id}"
                )
            discovered, statuses = await self.discover()
            if (
                execution_provider == "unsloth"
                and "unsloth" in statuses
                and not statuses["unsloth"].reachable
            ):
                raise ValueError(
                    "Unsloth Studio is not reachable; start Unsloth Studio or select Native Providers."
                )
            models = self._filter_models(discovered, mode, list(model_ids or []))
            if not models:
                raise ValueError("No LLM models available for benchmarking")
            unsloth_models = [
                model for model in discovered if model.provider == "unsloth"
            ]
            run_id = str(uuid.uuid4())
            now = datetime.now().astimezone()
            created_at = now.isoformat()
            stamp = now.strftime("%Y-%m-%d %H:%M")
            raw_session = (session_name or "").strip()[:120]
            resolved_session = (
                f"{raw_session} · {stamp}" if raw_session else f"Benchmark · {stamp}"
            )
            await self.database.create_run(
                run_id=run_id,
                created_at=created_at,
                status="running",
                mode=mode,
                execution_provider=execution_provider,
                session_name=resolved_session,
                selected_models_json=json.dumps([model.id for model in models]),
                selected_suites_json=json.dumps(selected_suites),
                selected_tasks_json=json.dumps(selected_tasks),
                worker_id=WORKER_ID,
            )
            self._active_run_id = run_id
            task = asyncio.create_task(
                self._execute(
                    run_id,
                    models,
                    tasks,
                    selected_suites,
                    selected_tasks,
                    execution_provider,
                    unsloth_models,
                )
            )
            self._active_task = task
            task.add_done_callback(
                lambda completed: setattr(self, "_active_task", None)
                if self._active_task is completed
                else None
            )
            return {
                "id": run_id,
                "created_at": created_at,
                "finished_at": None,
                "status": "running",
                "mode": mode,
                "execution_provider": execution_provider,
                "session_name": resolved_session,
                "selected_models": [model.id for model in models],
                "selected_suites": selected_suites,
                "selected_tasks": selected_tasks,
                "summary": None,
                "error": None,
            }

    def _filter_models(
        self, discovered: Sequence[DiscoveredModel], mode: str, model_ids: list[str]
    ) -> list[DiscoveredModel]:
        models = [model for model in discovered if model.model_type == "llm"]
        if mode == "custom" and model_ids:
            wanted = set(model_ids)
            selected = [model for model in models if model.id in wanted]
            missing = wanted - {model.id for model in selected}
            if missing:
                raise ValueError(
                    f"Unknown model ids: {', '.join(sorted(missing))}"
                )
            return selected
        return models

    @staticmethod
    def _normalize_model_name(name: str) -> str:
        cleaned = name.strip().lower().split("@", 1)[0].rsplit("/", 1)[-1]
        cleaned = re.sub(r":(?:latest|(?:ud-)?(?:i?q\d[^\s]*|f16|bf16))$", "", cleaned)
        cleaned = re.sub(r"(?:-it)?-gguf$", "", cleaned)
        return re.sub(r"[:/_]+", "-", cleaned)

    def _resolve_runtime_model(
        self,
        model: DiscoveredModel,
        execution_provider: str,
        unsloth_models: Sequence[DiscoveredModel],
    ) -> DiscoveredModel:
        """Route a discovered model through Unsloth Studio when requested."""
        if execution_provider != "unsloth" or model.provider == "unsloth":
            return model
        resolved_key = model.model_key
        exact = next(
            (
                candidate.model_key
                for candidate in unsloth_models
                if candidate.model_key == model.model_key
                or candidate.display_name == model.model_key
            ),
            None,
        )
        if exact is not None:
            resolved_key = exact
        else:
            target_norm = self._normalize_model_name(model.model_key)
            fuzzy = next(
                (
                    candidate.model_key
                    for candidate in unsloth_models
                    if (
                        self._normalize_model_name(candidate.model_key) == target_norm
                        or self._normalize_model_name(candidate.display_name) == target_norm
                        or self._normalize_model_name(candidate.model_key).endswith(
                            f"-{target_norm}"
                        )
                    )
                ),
                None,
            )
            if fuzzy is not None:
                resolved_key = fuzzy
        return model.model_copy(
            update={
                "provider": "unsloth",
                "model_key": resolved_key,
                "capabilities": [
                    cap for cap in model.capabilities if cap != "decision"
                ],
            }
        )

    def cancel_run(self, run_id: str) -> bool:
        """Request cooperative cancellation; the current step still finishes cleanly."""
        if run_id != self._active_run_id:
            return False
        self._cancel_requested.add(run_id)
        return True

    def _cancelled(self, run_id: str) -> bool:
        return run_id in self._cancel_requested

    async def _is_sole_loaded_model(self, provider: str, model_key: str) -> bool:
        """True when only the requested model is resident across all providers."""
        getter = getattr(self.lifecycle_manager, "get_loaded_models", None)
        if getter is None:
            return False
        status = await getter()
        if provider in getattr(status, "unreachable_providers", ()):
            return False
        provider_lists = {
            "ollama": getattr(status, "loaded_ollama", ()),
            "lmstudio": getattr(status, "loaded_lmstudio", ()),
            "unsloth": getattr(status, "loaded_unsloth", ()),
        }
        if any(items for name, items in provider_lists.items() if name != provider):
            return False
        target_loaded = list(provider_lists.get(provider, ()))
        if len(target_loaded) != 1:
            return False
        if provider == "unsloth":
            return (
                matches_unsloth_key(target_loaded[0], model_key)
                or self._normalize_model_name(target_loaded[0])
                == self._normalize_model_name(model_key)
            )
        return matches_loaded_key(target_loaded[0], model_key)

    async def _resolve_active_unsloth_model(
        self, model: DiscoveredModel
    ) -> DiscoveredModel:
        """Align chat model_key with Unsloth Studio's active served model id."""
        if model.provider != "unsloth":
            return model
        try:
            async with httpx.AsyncClient(
                base_url=settings.unsloth_base_url,
                headers=unsloth_headers(),
                timeout=3.0,
            ) as client:
                response = await client.get("/api/inference/status")
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError, OSError):
            return model
        if not isinstance(payload, dict):
            return model
        candidates: list[str] = []
        active = payload.get("active_model")
        if isinstance(active, str) and active.strip():
            candidates.append(active.strip())
        for item in payload.get("loaded") or ():
            if isinstance(item, str) and item.strip():
                candidates.append(item.strip())
        for candidate in candidates:
            if (
                matches_unsloth_key(candidate, model.model_key)
                or self._normalize_model_name(candidate)
                == self._normalize_model_name(model.model_key)
            ):
                return model.model_copy(update={"model_key": candidate})
        return model

    def _select_tasks_for_model(
        self,
        model: DiscoveredModel,
        base_tasks: Sequence[BenchmarkTask],
        selected_suites: Sequence[str],
        selected_tasks: Sequence[str] = (),
    ) -> tuple[BenchmarkTask, ...]:
        """Restrict decision-only models to System 1 tasks in an unfiltered run."""
        capabilities = set(model.capabilities or [])
        decision_only = "decision" in capabilities and "completion" not in capabilities
        if decision_only and not selected_suites and not selected_tasks:
            system1_tasks = tuple(
                task for task in base_tasks if task.suite_id == "system1_decisions"
            )
            if system1_tasks:
                return system1_tasks
        return tuple(base_tasks)

    async def _emit(self, run_id: str, event: str, data: dict[str, Any]) -> None:
        record = BenchmarkEvent(
            event=event,
            run_id=run_id,
            timestamp=datetime.now().astimezone().isoformat(),
            data=data,
        )
        self._history[run_id].append(record)
        while len(self._history) > _MAX_HISTORY_RUNS:
            oldest = next(iter(self._history))
            if oldest == run_id:
                break
            del self._history[oldest]
        with suppress(Exception):
            await self.database.insert_run_event(
                run_id=run_id,
                event=event,
                timestamp=record.timestamp,
                data_json=json.dumps(data, ensure_ascii=False),
            )
        for queue in list(self._subscribers.get(run_id, ())):
            queue.put_nowait(record)

    async def _hydrate_events(self, run_id: str) -> None:
        """Restore an empty in-memory timeline from the persisted event log."""
        if self._history.get(run_id):
            return
        with suppress(Exception):
            rows = await self.database.get_run_events(run_id)
            for row in rows:
                data: Any = {}
                with suppress(ValueError, TypeError):
                    data = json.loads(row["data_json"])
                if not isinstance(data, dict):
                    data = {}
                self._history[run_id].append(
                    BenchmarkEvent(
                        event=row["event"],
                        run_id=run_id,
                        timestamp=row["timestamp"],
                        data=data,
                    )
                )

    async def subscribe(self, run_id: str) -> AsyncIterator[BenchmarkEvent]:
        """Yield past events first, then live events until the run terminates."""
        await self._hydrate_events(run_id)
        queue: asyncio.Queue[BenchmarkEvent | None] = asyncio.Queue()
        self._subscribers[run_id].add(queue)
        try:
            for event in list(self._history.get(run_id, ())):
                yield event
                if event.event in TERMINAL_EVENTS:
                    return
            while True:
                event = await queue.get()
                if event is None:
                    return
                yield event
                if event.event in TERMINAL_EVENTS:
                    return
        finally:
            subscribers = self._subscribers.get(run_id)
            if subscribers is not None:
                subscribers.discard(queue)
                if not subscribers:
                    self._subscribers.pop(run_id, None)

    async def event_stream(self, run_id: str) -> AsyncIterator[str]:
        """Serialize benchmark events as Server-Sent Events with keepalives."""
        stream = aiter(self.subscribe(run_id))
        try:
            while True:
                try:
                    event = await asyncio.wait_for(anext(stream), timeout=8.0)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                except StopAsyncIteration:
                    return
                yield event.to_sse()
        finally:
            aclose = getattr(stream, "aclose", None)
            if aclose is not None:
                await aclose()

    async def _execute(
        self,
        run_id: str,
        models: Sequence[DiscoveredModel],
        tasks: Sequence[BenchmarkTask],
        selected_suites: Sequence[str] = (),
        selected_tasks: Sequence[str] = (),
        execution_provider: str = "native",
        unsloth_models: Sequence[DiscoveredModel] = (),
    ) -> None:
        summary: dict[str, Any] = {
            "models_total": len(models),
            "models_completed": 0,
            "tasks_total": 0,
            "tasks_passed": 0,
            "score_sum": 0.0,
            "average_score": 0.0,
            "errors": [],
        }
        error: str | None = None
        try:
            for model in models:
                if self._cancelled(run_id):
                    break
                runtime_model = self._resolve_runtime_model(
                    model, execution_provider, unsloth_models
                )
                model_tasks = self._select_tasks_for_model(
                    runtime_model, tasks, selected_suites, selected_tasks
                )
                await self._emit(
                    run_id,
                    "model_loading",
                    {
                        "model_id": runtime_model.id,
                        "display_name": runtime_model.display_name,
                        "provider": runtime_model.provider,
                    },
                )
                try:
                    if await self._is_sole_loaded_model(
                        runtime_model.provider, runtime_model.model_key
                    ):
                        load_time_ms = 0.0
                    else:
                        load_time_ms = await self.lifecycle_manager.load_model(
                            runtime_model.provider, runtime_model.model_key
                        )
                    runtime_model = await self._resolve_active_unsloth_model(
                        runtime_model
                    )
                    await self._emit(
                        run_id,
                        "model_loaded",
                        {
                            "model_id": runtime_model.id,
                            "provider": runtime_model.provider,
                            "load_time_ms": load_time_ms,
                        },
                    )
                    for task in model_tasks:
                        if self._cancelled(run_id):
                            break
                        await self._run_task(
                            run_id, runtime_model, task, load_time_ms, summary
                        )
                    if not self._cancelled(run_id):
                        summary["models_completed"] += 1
                except Exception as exc:  # One model must not abort the whole run.
                    safe = safe_message(exc, "Model execution")
                    summary["errors"].append(f"{runtime_model.id}: {safe}")
                    await self._emit(
                        run_id,
                        "model_error",
                        {"model_id": runtime_model.id, "error": safe},
                    )
                finally:
                    await self._emit(
                        run_id,
                        "model_unloading",
                        {
                            "model_id": runtime_model.id,
                            "provider": runtime_model.provider,
                        },
                    )
                    clean = False
                    unload_error: str | None = None
                    try:
                        await self.lifecycle_manager.unload_all()
                        clean = (await self.lifecycle_manager.get_loaded_models()).clean
                    except Exception as exc:
                        unload_error = safe_message(exc, "Model unload")
                        summary["errors"].append(f"{model.id} unload: {unload_error}")
                    await self._emit(
                        run_id,
                        "model_unloaded",
                        {"model_id": model.id, "clean": clean, "error": unload_error},
                    )
        except Exception as exc:
            error = safe_message(exc, "Benchmark run")
        finally:
            if summary["tasks_total"]:
                summary["average_score"] = round(
                    summary["score_sum"] / summary["tasks_total"], 2
                )
            status = "cancelled" if self._cancelled(run_id) else "completed"
            if error is not None:
                status = "failed"
            await self.database.update_run(
                run_id,
                status=status,
                finished_at=datetime.now().astimezone().isoformat(),
                summary_json=json.dumps(summary),
                error=error,
            )
            await self._emit(
                run_id,
                "run_cancelled"
                if status == "cancelled"
                else "run_failed"
                if status == "failed"
                else "run_completed",
                {"status": status, "summary": summary, "error": error},
            )
            async with self._lock:
                if self._active_run_id == run_id:
                    self._active_run_id = None
            self._cancel_requested.discard(run_id)
            for queue in list(self._subscribers.get(run_id, ())):
                queue.put_nowait(None)

    async def _run_task(
        self,
        run_id: str,
        model: DiscoveredModel,
        task: BenchmarkTask,
        load_time_ms: float | None,
        summary: dict[str, Any],
    ) -> None:
        await self._emit(
            run_id,
            "task_started",
            {
                "model_id": model.id,
                "suite_id": task.suite_id,
                "task_id": task.id,
                "title": task.title,
            },
        )
        sampler = HardwareSampler(
            interval_sec=0.5,
            database=self.database,
            run_id=run_id,
            model_id=model.id,
            task_id=task.id,
        )
        tool_trace: list[dict[str, Any]] = []
        environment: ToolEnvironment | None = None
        results: list[InferenceResult] = []
        output = ""
        task_error: str | None = None
        sampler.start()
        try:
            if task.system1_payload is not None:
                payload = task.system1_payload
                result = await self.inference.system_one(
                    model,
                    str(payload.get("state") or ""),
                    payload.get("questions") or {},
                )
                results = [result]
                output = result.text
            elif task.uses_tools:
                output, tool_trace, environment, results = await self._run_tool_task(
                    model, task
                )
            else:
                messages = [
                    {
                        "role": "system",
                        "content": (
                            "You are a careful engineer. Follow the task exactly, "
                            "answer in English, and preserve all required formatting."
                        ),
                    },
                    {
                        "role": "user",
                        "content": task.prompt
                        + (f"\n\nFIXTURE:\n{task.fixture}" if task.fixture else ""),
                    },
                ]
                result = await self.inference.stream(model, messages)
                results = [result]
                output = result.text
        except Exception as exc:
            task_error = safe_message(exc, "Task execution")
        finally:
            await sampler.stop()
        telemetry = sampler.summary()
        score = 0.0
        max_score = 0.0
        passed = False
        breakdown: dict[str, Any] = {}
        if task_error is None:
            evaluation = evaluate(task, output, tool_trace, environment)
            score, max_score, passed, breakdown = evaluation

        prompt_tokens = sum(result.prompt_tokens for result in results)
        completion_tokens = sum(result.completion_tokens for result in results)
        ttft_ms = next(
            (result.ttft_ms for result in results if result.ttft_ms > 0), 0.0
        )
        duration_ms = sum(result.duration_ms for result in results)
        tokens_per_sec = (
            round(completion_tokens / (duration_ms / 1000.0), 2)
            if duration_ms > 0
            else 0.0
        )
        row = {
            "run_id": run_id,
            "model_id": model.id,
            "provider": model.provider,
            "model_key": model.model_key,
            "suite_id": task.suite_id,
            "task_id": task.id,
            "task_title": task.title,
            "category": task.category,
            "status": "failed" if task_error else "completed",
            "score": score,
            "max_score": max_score,
            "passed": int(passed),
            "load_time_ms": load_time_ms,
            "ttft_ms": ttft_ms,
            "duration_ms": duration_ms,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
            "tokens_per_sec": tokens_per_sec,
            "peak_ram_mb": telemetry["peak_ram_mb"],
            "peak_vram_mb": telemetry["peak_vram_mb"],
            "avg_cpu_percent": telemetry["avg_cpu_percent"],
            "avg_gpu_util_percent": telemetry["avg_gpu_util_percent"],
            "raw_output": output,
            "tool_trace_json": json.dumps(tool_trace, ensure_ascii=False),
            "score_breakdown_json": json.dumps(breakdown, ensure_ascii=False),
            "error": task_error,
            "created_at": datetime.now().astimezone().isoformat(),
        }
        await self.database.insert_task_result(row)
        summary["tasks_total"] += 1
        summary["tasks_passed"] += int(passed)
        summary["score_sum"] += score
        await self._emit(
            run_id,
            "task_completed",
            {
                "model_id": model.id,
                "task_id": task.id,
                "score": score,
                "max_score": max_score,
                "passed": passed,
                "status": row["status"],
                "error": task_error,
            },
        )

    async def _run_tool_task(
        self, model: DiscoveredModel, task: BenchmarkTask
    ) -> tuple[
        str,
        list[dict[str, Any]],
        ToolEnvironment,
        list[InferenceResult],
    ]:
        environment = self._environment_factories[task.tool_env]()
        available = {
            schema["function"]["name"]: schema
            for schema in environment.tools
            if schema["function"]["name"] in set(task.tools)
        }
        tools = list(available.values())
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": (
                    "You are completing a benchmark task in English. Use the supplied "
                    "tools with valid JSON arguments, ground every figure in tool "
                    "results, and recover from tool errors by reading their hints. "
                    "When all required information is available, stop calling tools "
                    "and give a complete final answer."
                ),
            },
            {"role": "user", "content": task.prompt},
        ]
        trace: list[dict[str, Any]] = []
        results: list[InferenceResult] = []
        final_text = ""
        for turn in range(task.max_turns):
            result = await self.inference.stream(model, messages, tools)
            results.append(result)
            final_text = result.text
            if not result.tool_calls:
                break
            function_calls: list[dict[str, Any]] = []
            tool_messages: list[dict[str, Any]] = []
            for index, call in enumerate(result.tool_calls):
                name = str(call.get("name", ""))
                arguments = call.get("arguments") or {}
                call_id = f"call_{turn}_{index}"
                tool_result = await environment.execute(
                    name, arguments, allowed=set(available)
                )
                trace.append(
                    {
                        "turn": turn,
                        "tool": name,
                        "arguments": arguments,
                        "result": tool_result,
                    }
                )
                function_calls.append(
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": json.dumps(arguments),
                        },
                    }
                )
                tool_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": name,
                        "content": json.dumps(tool_result, ensure_ascii=False),
                    }
                )
            messages.append(
                {
                    "role": "assistant",
                    "content": result.text or "",
                    "tool_calls": function_calls,
                }
            )
            messages.extend(tool_messages)
        text_fallback = "\n\n".join(r.text for r in results if r.text.strip())
        resolved_text = final_text if final_text.strip() else text_fallback
        return resolved_text, trace, environment, results

    async def get_run(self, run_id: str) -> dict[str, Any] | None:
        return await self.database.get_run(run_id)

    async def list_runs(self, limit: int = 100) -> list[dict[str, Any]]:
        return await self.database.list_runs(limit)

    async def get_task_results(self, run_id: str) -> list[dict[str, Any]]:
        rows = await self.database.get_run_task_results(run_id)
        return enrich_task_prompts(rows)

    async def _run_detail(self, row: dict[str, Any]) -> BenchmarkRunDetail:
        """Build the full detail payload for a stored run row."""
        summary = BenchmarkRunSummary.from_row(row)
        results = await self.get_task_results(summary.id)
        return BenchmarkRunDetail(
            **summary.model_dump(),
            task_results=results,
            report=LeaderboardResponse(**build_report(results)),
        )

    async def get_active_run_state(self) -> dict[str, Any]:
        """Return the active run plus replayable events for a reconnecting tab."""
        run_id = self._active_run_id
        if run_id is None:
            return {"active": False, "run": None, "events": []}
        row = await self.database.get_run(run_id)
        if row is None:
            return {"active": False, "run": None, "events": []}
        await self._hydrate_events(run_id)
        events = [
            {
                "event": event.event,
                "run_id": event.run_id,
                "timestamp": event.timestamp,
                "data": event.data,
            }
            for event in self._history.get(run_id, ())
        ]
        return {
            "active": row["status"] == "running",
            "run": await self._run_detail(row),
            "events": events,
        }


benchmark_runner = BenchmarkRunner()
