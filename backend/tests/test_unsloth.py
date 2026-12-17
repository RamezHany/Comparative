"""Tests for Unsloth Studio discovery, lifecycle, inference, and execution routing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.api import routes
from app.benchmarks.runner import BenchmarkRunner
from app.config import settings
from app.db import Database
from app.schemas import DiscoveredModel, LifecycleStatus, ProviderStatus
from app.services import discovery, inference, lifecycle
from app.services.inference import InferenceClient, InferenceResult


def _mock_unsloth_transport(
    routes_map: dict[tuple[str, str], tuple[int, Any]],
    captured_headers: list[dict[str, str]] | None = None,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if captured_headers is not None:
            captured_headers.append(dict(request.headers))
        key = (request.method.upper(), request.url.path)
        if key not in routes_map:
            return httpx.Response(404, json={"detail": "not found"})
        status_code, payload = routes_map[key]
        if isinstance(payload, bytes):
            return httpx.Response(
                status_code,
                content=payload,
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(status_code, json=payload)

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_discover_unsloth_models_parses_entries_and_sends_bearer_header(
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(settings, "unsloth_base_url", "http://127.0.0.1:8888")
    monkeypatch.setattr(settings, "unsloth_api_key", "sk-unsloth-test")
    captured_headers: list[dict[str, str]] = []

    transport = _mock_unsloth_transport(
        {
            ("GET", "/v1/models"): (
                200,
                {
                    "data": [
                        {
                            "id": "unsloth/Qwen2.5-7B-Instruct-GGUF",
                            "quantization": "Q4_K_M",
                            "context_length": 32768,
                            "loaded": True,
                            "size_bytes": 4_500_000_000,
                        },
                        {
                            "id": "nomic-embed-text",
                            "type": "embedding",
                            "loaded": False,
                        },
                    ]
                },
            )
        },
        captured_headers=captured_headers,
    )

    real_async_client = httpx.AsyncClient

    def patched_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(discovery.httpx, "AsyncClient", patched_client)

    models, status = await discovery.discover_unsloth_models()
    assert status.reachable is True
    assert status.model_count == 2
    assert captured_headers[0].get("authorization") == "Bearer sk-unsloth-test"

    by_key = {m.model_key: m for m in models}
    llm = by_key["unsloth/Qwen2.5-7B-Instruct-GGUF"]
    assert llm.provider == "unsloth"
    assert llm.model_type == "llm"
    assert llm.is_loaded is True
    assert llm.quantization == "Q4_K_M"
    assert llm.max_context_length == 32768
    assert by_key["nomic-embed-text"].model_type == "embedding"


@pytest.mark.asyncio
async def test_unsloth_lifecycle_optional_when_offline_and_unloads_when_active(
    monkeypatch: Any,
) -> None:
    manager = lifecycle.ModelLifecycleManager()
    monkeypatch.setattr(manager, "_ollama_loaded_keys", lambda: _async_val(set()))
    monkeypatch.setattr(manager, "_lmstudio_loaded_keys", lambda: _async_val(set()))
    monkeypatch.setattr(lifecycle, "run_lms", lambda *_args, **_kwargs: _async_val(""))
    monkeypatch.setattr(lifecycle.asyncio, "sleep", lambda _sec: _async_val(None))

    # Offline Unsloth before ever being observed active should leave clean=True
    monkeypatch.setattr(
        manager,
        "_unsloth_loaded_keys",
        lambda: _async_val(set()),
    )
    await manager.unload_all()
    status_offline = await manager.get_loaded_models()
    assert status_offline.clean is True
    assert status_offline.loaded_unsloth == []

    # Once Unsloth is observed active, unload_all calls _unload_unsloth_once
    loaded_state = {"unsloth/Qwen2.5-7B-Instruct-GGUF"}
    unload_calls: list[str] = []

    async def fake_unsloth_keys() -> set[str]:
        return set(loaded_state)

    async def fake_unload_unsloth(model_key: str) -> None:
        unload_calls.append(model_key)
        loaded_state.discard(model_key)

    monkeypatch.setattr(manager, "_unsloth_loaded_keys", fake_unsloth_keys)
    monkeypatch.setattr(manager, "_unload_unsloth_once", fake_unload_unsloth)

    await manager.unload_all()
    status_after = await manager.get_loaded_models()
    assert unload_calls == ["unsloth/Qwen2.5-7B-Instruct-GGUF"]
    assert status_after.clean is True
    assert status_after.loaded_unsloth == []


@pytest.mark.asyncio
async def test_unsloth_inference_streams_with_auth_header(monkeypatch: Any) -> None:
    monkeypatch.setattr(settings, "unsloth_base_url", "http://127.0.0.1:8888")
    monkeypatch.setattr(settings, "unsloth_api_key", "sk-unsloth-secret")
    captured_headers: list[dict[str, str]] = []

    sse_body = (
        b'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\n'
        b'data: {"choices":[{"delta":{"content":" world"}}],"usage":{"prompt_tokens":10,"completion_tokens":2}}\n\n'
        b"data: [DONE]\n\n"
    )
    transport = _mock_unsloth_transport(
        {("POST", "/v1/chat/completions"): (200, sse_body)},
        captured_headers=captured_headers,
    )
    real_async_client = httpx.AsyncClient

    def patched_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(inference.httpx, "AsyncClient", patched_client)

    client = InferenceClient()
    model = DiscoveredModel(
        id="unsloth:unsloth/Qwen2.5-7B-Instruct-GGUF",
        provider="unsloth",
        model_key="unsloth/Qwen2.5-7B-Instruct-GGUF",
        display_name="Qwen2.5-7B-Instruct-GGUF",
        model_type="llm",
    )
    result = await client.stream(
        model,
        [{"role": "user", "content": "Say hello"}],
    )
    assert result.text == "Hello world"
    assert result.prompt_tokens == 10
    assert result.completion_tokens == 2
    assert captured_headers[0].get("authorization") == "Bearer sk-unsloth-secret"


@pytest.mark.asyncio
async def test_runner_execution_provider_unsloth_routes_ollama_model(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "bench.db")
    await db.init_db()

    ollama_model = DiscoveredModel(
        id="ollama:qwen2.5:7b",
        provider="ollama",
        model_key="qwen2.5:7b",
        display_name="qwen2.5:7b",
        model_type="llm",
    )

    async def fake_discover_all() -> tuple[list[DiscoveredModel], dict[str, ProviderStatus]]:
        return (
            [ollama_model],
            {
                "ollama": ProviderStatus(reachable=True, model_count=1, source="api"),
                "lmstudio": ProviderStatus(reachable=False, model_count=0, source="cli"),
                "unsloth": ProviderStatus(
                    reachable=True, model_count=1, source="http://localhost:8888"
                ),
            },
        )

    load_calls: list[tuple[str, str]] = []
    infer_calls: list[tuple[str, str]] = []

    class FakeLifecycle:
        async def unload_all(self) -> LifecycleStatus:
            return LifecycleStatus(
                loaded_ollama=[], loaded_lmstudio=[], loaded_unsloth=[], clean=True
            )

        async def load_model(self, provider: str, model_key: str) -> LifecycleStatus:
            load_calls.append((provider, model_key))
            return LifecycleStatus(
                loaded_ollama=[],
                loaded_lmstudio=[],
                loaded_unsloth=[model_key] if provider == "unsloth" else [],
                clean=False,
            )

        async def unload_model(self, provider: str, model_key: str) -> LifecycleStatus:
            return LifecycleStatus(
                loaded_ollama=[], loaded_lmstudio=[], loaded_unsloth=[], clean=True
            )

    class FakeInference:
        async def stream(
            self,
            model: DiscoveredModel,
            messages: Any,
            tools: Any = None,
            *,
            timeout_sec: float = 300.0,
        ) -> InferenceResult:
            infer_calls.append((model.provider, model.model_key))
            return InferenceResult(
                text="Paris",
                prompt_tokens=12,
                completion_tokens=1,
                ttft_ms=10.0,
                duration_ms=25.0,
                tokens_per_sec=40.0,
            )

    runner = BenchmarkRunner(
        database=db,
        lifecycle=FakeLifecycle(),  # type: ignore[arg-type]
        inference=FakeInference(),  # type: ignore[arg-type]
        discover=fake_discover_all,
    )
    summary = await runner.start_run(
        mode="custom",
        model_ids=["ollama:qwen2.5:7b"],
        suite_ids=["coding_engineering"],
        task_ids=["coding_bug_fix"],
        execution_provider="unsloth",
    )
    assert summary["execution_provider"] == "unsloth"
    assert runner._active_task is not None
    await runner._active_task

    assert load_calls == [("unsloth", "qwen2.5:7b")]
    assert infer_calls
    assert all(provider == "unsloth" for provider, _ in infer_calls)

    stored = await db.get_run(summary["id"])
    assert stored is not None
    assert stored["execution_provider"] == "unsloth"


@pytest.mark.asyncio
async def test_runner_rejects_unsloth_execution_when_unreachable(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "bench.db")
    await db.init_db()

    ollama_model = DiscoveredModel(
        id="ollama:qwen2.5:7b",
        provider="ollama",
        model_key="qwen2.5:7b",
        display_name="qwen2.5:7b",
        model_type="llm",
    )

    async def fake_discover_all() -> tuple[list[DiscoveredModel], dict[str, ProviderStatus]]:
        return (
            [ollama_model],
            {
                "ollama": ProviderStatus(reachable=True, model_count=1, source="api"),
                "lmstudio": ProviderStatus(reachable=False, model_count=0, source="cli"),
                "unsloth": ProviderStatus(
                    reachable=False,
                    model_count=0,
                    source="http://localhost:8888",
                    error="connection refused",
                ),
            },
        )

    runner = BenchmarkRunner(database=db, discover=fake_discover_all)

    with pytest.raises(ValueError, match="Unsloth Studio"):
        await runner.start_run(
            mode="custom",
            model_ids=["ollama:qwen2.5:7b"],
            suite_ids=["coding_engineering"],
            task_ids=["coding_bug_fix"],
            execution_provider="unsloth",
        )


def test_api_accepts_execution_provider(monkeypatch: Any) -> None:
    captured: dict[str, Any] = {}

    async def fake_start(
        mode: str,
        model_ids: Any = None,
        suite_ids: Any = None,
        task_ids: Any = None,
        execution_provider: str = "native",
    ) -> dict[str, Any]:
        captured["execution_provider"] = execution_provider
        return {
            "id": "run-unsloth",
            "created_at": "2026-01-01T00:00:00Z",
            "finished_at": None,
            "status": "running",
            "mode": mode,
            "execution_provider": execution_provider,
            "selected_models": model_ids or [],
            "selected_suites": suite_ids or [],
            "selected_tasks": task_ids or [],
            "summary": None,
            "error": None,
        }

    monkeypatch.setattr(routes.benchmark_runner, "start_run", fake_start)

    with TestClient(app_main.app) as client:
        response = client.post(
            "/api/benchmarks/runs",
            json={
                "mode": "custom",
                "model_ids": ["unsloth:qwen2.5-7b"],
                "suite_ids": ["reasoning"],
                "task_ids": ["reason_logic_grid"],
                "execution_provider": "unsloth",
            },
        )
        assert response.status_code == 201
        data = response.json()
        assert data["execution_provider"] == "unsloth"
        assert captured["execution_provider"] == "unsloth"


@pytest.mark.asyncio
async def test_unsloth_ref_load_spec_and_reuse_loaded(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    parsed = discovery.parse_unsloth_models(
        {
            "data": [
                {
                    "id": "gemma-4-E4B-it-GGUF",
                    "quant": "Q4_K_M",
                    "loaded": True,
                    "context_length": 42752,
                },
                {
                    "id": "lmstudio-community/gemma-4-E4B-it-GGUF",
                    "display_name": "gemma-4-E4B-it-GGUF",
                    "quant": "Q4_K_M",
                    "loaded": False,
                },
            ]
        }
    )
    assert len(parsed) == 1
    assert parsed[0].model_key == "lmstudio-community/gemma-4-E4B-it-GGUF"
    assert parsed[0].is_loaded is True

    manager = lifecycle.ModelLifecycleManager()

    async def fake_request(
        method: str, path: str, payload: Any = None, **_kwargs: Any
    ) -> Any:
        if method == "GET" and path == "/v1/models":
            return {"data": [{"id": "lmstudio-community/gemma-4-E4B-it-GGUF", "quant": "Q4_K_M"}]}
        if method == "GET" and path == "/api/hub/local":
            return {
                "models": [
                    {
                        "id": "lmstudio-community/gemma-4-E4B-it-GGUF",
                        "load_id": "lmstudio-community/gemma-4-E4B-it-GGUF",
                        "model_id": "lmstudio-community/gemma-4-E4B-it-GGUF",
                        "partial": True,
                        "capabilities": {"can_chat": False},
                    },
                    {
                        "id": "ref:57aad82e0b3494186da756741015d4df",
                        "load_id": "ref:57aad82e0b3494186da756741015d4df",
                        "model_id": "lmstudio-community/gemma-4-E4B-it-GGUF",
                        "display_name": "gemma-4-E4B-it-GGUF",
                        "source": "lmstudio",
                        "partial": False,
                        "capabilities": {"can_chat": True},
                    },
                ]
            }
        return {}

    monkeypatch.setattr(manager, "_request", fake_request)
    load_path, variant = await manager._resolve_unsloth_load_spec(
        "lmstudio-community/gemma-4-E4B-it-GGUF"
    )
    assert load_path == "ref:57aad82e0b3494186da756741015d4df"
    assert variant == "Q4_K_M"

    lm_model = DiscoveredModel(
        id="lmstudio:google/gemma-4-e4b",
        provider="lmstudio",
        model_key="google/gemma-4-e4b",
        display_name="Gemma 4 E4B",
        model_type="llm",
    )
    resolved = BenchmarkRunner()._resolve_runtime_model(lm_model, "unsloth", parsed)
    assert resolved.provider == "unsloth"
    assert resolved.model_key == "lmstudio-community/gemma-4-E4B-it-GGUF"

    db = Database(tmp_path / "reuse.db")
    await db.init_db()

    async def fake_discover_all() -> tuple[list[DiscoveredModel], dict[str, ProviderStatus]]:
        return (
            parsed,
            {
                "ollama": ProviderStatus(reachable=False, model_count=0, source="api"),
                "lmstudio": ProviderStatus(reachable=False, model_count=0, source="cli"),
                "unsloth": ProviderStatus(
                    reachable=True, model_count=1, source="http://localhost:8888"
                ),
            },
        )

    load_called = False

    class AlreadyLoadedLifecycle:
        async def get_loaded_models(self) -> LifecycleStatus:
            return LifecycleStatus(
                loaded_ollama=[],
                loaded_lmstudio=[],
                loaded_unsloth=["gemma-4-E4B-it-GGUF"],
                clean=False,
            )

        async def load_model(self, _provider: str, _model_key: str) -> float:
            nonlocal load_called
            load_called = True
            return 100.0

        async def unload_all(self) -> None:
            return None

    class FakeInference:
        async def stream(
            self,
            _model: DiscoveredModel,
            _messages: Any,
            _tools: Any = None,
            *,
            timeout_sec: float = 300.0,
        ) -> InferenceResult:
            return InferenceResult(
                text="ok",
                prompt_tokens=5,
                completion_tokens=1,
                ttft_ms=5.0,
                duration_ms=10.0,
                tokens_per_sec=20.0,
            )

    runner = BenchmarkRunner(
        database=db,
        lifecycle=AlreadyLoadedLifecycle(),  # type: ignore[arg-type]
        inference=FakeInference(),  # type: ignore[arg-type]
        discover=fake_discover_all,
    )
    summary = await runner.start_run(
        mode="custom",
        model_ids=[parsed[0].id],
        suite_ids=["coding_engineering"],
        task_ids=["coding_bug_fix"],
    )
    assert runner._active_task is not None
    await runner._active_task
    assert load_called is False


@pytest.mark.asyncio
async def test_unsloth_unload_prefers_active_loaded_key(
    monkeypatch: Any,
) -> None:
    manager = lifecycle.ModelLifecycleManager()
    resident = {"gemma-4-E4B-it-GGUF"}
    unload_payloads: list[Any] = []

    async def fake_keys() -> set[str]:
        return set(resident)

    async def fake_request(
        method: str, path: str, payload: Any = None, **_kwargs: Any
    ) -> Any:
        if method == "POST" and path == "/api/inference/unload":
            unload_payloads.append(payload)
            model_path = (payload or {}).get("model_path")
            if model_path in resident:
                resident.discard(model_path)
        return {}

    monkeypatch.setattr(manager, "_unsloth_loaded_keys", fake_keys)
    monkeypatch.setattr(manager, "_request", fake_request)

    await manager.unload_model("unsloth", "lmstudio-community/gemma-4-E4B-it-GGUF")
    assert unload_payloads == [{"model_path": "gemma-4-E4B-it-GGUF"}]
    assert resident == set()


def test_api_persists_session_name_with_timestamp(monkeypatch: Any) -> None:
    captured: dict[str, Any] = {}

    async def fake_start(
        mode: str,
        model_ids: Any = None,
        suite_ids: Any = None,
        task_ids: Any = None,
        execution_provider: str = "native",
        session_name: str | None = None,
    ) -> dict[str, Any]:
        captured["session_name"] = session_name
        return {
            "id": "run-session",
            "created_at": "2026-12-17T18:05:00+02:00",
            "finished_at": None,
            "status": "running",
            "mode": mode,
            "execution_provider": execution_provider,
            "session_name": f"{session_name} · 2026-12-17 18:05",
            "selected_models": model_ids or [],
            "selected_suites": suite_ids or [],
            "selected_tasks": task_ids or [],
            "summary": None,
            "error": None,
        }

    monkeypatch.setattr(routes.benchmark_runner, "start_run", fake_start)

    with TestClient(app_main.app) as client:
        response = client.post(
            "/api/benchmarks/runs",
            json={
                "mode": "custom",
                "model_ids": ["unsloth:qwen2.5-7b"],
                "suite_ids": ["coding_engineering"],
                "task_ids": ["coding_bug_fix"],
                "execution_provider": "unsloth",
                "session_name": "Gemma Full",
            },
        )
        assert response.status_code == 201
        data = response.json()
        assert captured["session_name"] == "Gemma Full"
        assert data["session_name"].startswith("Gemma Full · ")


def test_export_run_ai_review_contains_prompts_timings_telemetry_and_scores(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    from app.benchmarks import exporter
    from app.benchmarks.advisor import build_report
    from app.schemas import HardwareSnapshot

    run = {
        "id": "run-ai-review",
        "created_at": "2026-12-17T18:00:00+02:00",
        "finished_at": "2026-12-17T18:02:00+02:00",
        "status": "completed",
        "mode": "custom",
        "execution_provider": "unsloth",
        "session_name": "Gemma Full Unsloth · 2026-12-17 18:00",
        "summary": {"tasks_total": 2, "tasks_passed": 2, "average_score": 95.0},
    }
    task_results = [
        {
            "run_id": "run-ai-review",
            "model_id": "unsloth:lmstudio-community/gemma-4-E4B-it-GGUF",
            "provider": "unsloth",
            "model_key": "lmstudio-community/gemma-4-E4B-it-GGUF",
            "suite_id": "coding_engineering",
            "task_id": "coding_bug_fix",
            "task_title": "Fix a sliding-window rate limiter",
            "category": "coding_bugfix",
            "status": "passed",
            "score": 100.0,
            "max_score": 100.0,
            "passed": 1,
            "load_time_ms": 15000.0,
            "ttft_ms": 1200.0,
            "duration_ms": 8200.0,
            "prompt_tokens": 350,
            "completion_tokens": 180,
            "total_tokens": 530,
            "tokens_per_sec": 21.95,
            "peak_ram_mb": 14000.0,
            "peak_vram_mb": 4790.0,
            "avg_cpu_percent": 32.5,
            "avg_gpu_util_percent": 88.0,
            "raw_output": "```python\nclass SlidingWindowRateLimiter:\n    pass\n```",
            "tool_trace_json": "[]",
            "score_breakdown_json": '{"tests_passed": 100}',
            "error": None,
            "created_at": "2026-12-17T18:00:30+02:00",
        },
        {
            "run_id": "run-ai-review",
            "model_id": "unsloth:lmstudio-community/gemma-4-E4B-it-GGUF",
            "provider": "unsloth",
            "model_key": "lmstudio-community/gemma-4-E4B-it-GGUF",
            "suite_id": "seo_analytics_mcp",
            "task_id": "seo_mcp_audit",
            "task_title": "SEO audit and meta-tag optimization",
            "category": "seo_meta",
            "status": "passed",
            "score": 90.0,
            "max_score": 100.0,
            "passed": 1,
            "load_time_ms": 0.0,
            "ttft_ms": 950.0,
            "duration_ms": 6000.0,
            "prompt_tokens": 500,
            "completion_tokens": 220,
            "total_tokens": 720,
            "tokens_per_sec": 36.67,
            "peak_ram_mb": 14100.0,
            "peak_vram_mb": 4800.0,
            "avg_cpu_percent": 40.0,
            "avg_gpu_util_percent": 91.0,
            "raw_output": "Title and meta tags updated.",
            "tool_trace_json": '[{"tool": "seo_get_page_audit", "arguments": {"url": "/pricing"}}]',
            "score_breakdown_json": '{"tools_called": 50, "summary": 40}',
            "error": None,
            "created_at": "2026-12-17T18:00:40+02:00",
        },
    ]
    telemetry = [
        {
            "run_id": "run-ai-review",
            "model_id": "unsloth:lmstudio-community/gemma-4-E4B-it-GGUF",
            "task_id": "coding_bug_fix",
            "cpu_percent": 30.0,
            "ram_used_mb": 13900.0,
            "vram_used_mb": 4750.0,
            "gpu_util_percent": 85.0,
            "gpu_temp_c": 62.0,
        },
        {
            "run_id": "run-ai-review",
            "model_id": "unsloth:lmstudio-community/gemma-4-E4B-it-GGUF",
            "task_id": "coding_bug_fix",
            "cpu_percent": 35.0,
            "ram_used_mb": 14000.0,
            "vram_used_mb": 4790.0,
            "gpu_util_percent": 92.0,
            "gpu_temp_c": 65.0,
        },
    ]
    hw = HardwareSnapshot(
        timestamp="2026-12-17T18:00:00+02:00",
        cpu_percent=25.0,
        cpu_cores=12,
        cpu_freq_mhz=2100.0,
        ram_total_mb=16000.0,
        ram_used_mb=13000.0,
        ram_available_mb=3000.0,
        ram_percent=81.2,
        gpu_available=True,
        gpu_backend="nvidia",
        gpu_name="NVIDIA GeForce RTX 3050 6GB Laptop GPU",
        vram_total_mb=6144.0,
        vram_used_mb=4790.0,
        vram_percent=78.0,
        gpu_util_percent=91.0,
        gpu_temp_c=65.0,
    )
    report = build_report(task_results)
    markdown = exporter.export_run_ai_review(
        run, task_results, report, hardware=hw.model_dump(), telemetry_samples=telemetry
    )
    assert "Frontier LLM Audit & Workload Fit Packet" in markdown
    assert "NVIDIA GeForce RTX 3050 6GB Laptop GPU" in markdown
    assert "Gemma Full Unsloth · 2026-12-17 18:00" in markdown
    assert "You are a careful engineer." in markdown
    assert "You are completing a benchmark task in English." in markdown
    assert "Inter-task gap before start: 4000 ms" in markdown
    assert "Prompt Time (TTFT): 1200 ms" in markdown
    assert "Decode Time: 7000 ms" in markdown
    assert "Prompt tokens: 350 | Completion tokens: 180 | Total tokens: 530" in markdown
    assert "GPU Temp: 62–65 C" in markdown
    assert "seo_get_page_audit" in markdown
    assert "class SlidingWindowRateLimiter:" in markdown

    async def fake_get_run(run_id: str) -> dict[str, Any] | None:
        return run if run_id == "run-ai-review" else None

    async def fake_get_results(run_id: str) -> list[dict[str, Any]]:
        return task_results if run_id == "run-ai-review" else []

    async def fake_get_telemetry(run_id: str, **_kwargs: Any) -> list[dict[str, Any]]:
        return telemetry

    monkeypatch.setattr(routes.benchmark_runner, "get_run", fake_get_run)
    monkeypatch.setattr(routes.benchmark_runner, "get_task_results", fake_get_results)
    monkeypatch.setattr(routes.db, "get_run_telemetry", fake_get_telemetry)
    monkeypatch.setattr(routes, "get_hardware_snapshot", lambda: hw)

    with TestClient(app_main.app) as client:
        resp = client.get("/api/benchmarks/runs/run-ai-review/export-ai-review")
        assert resp.status_code == 200
        assert "text/markdown" in resp.headers["content-type"]
        assert "ai-review-run-run-ai-review.md" in resp.headers["content-disposition"]
        assert "NVIDIA GeForce RTX 3050 6GB Laptop GPU" in resp.text


@pytest.mark.asyncio
async def test_run_tool_task_preserves_prior_turn_text_when_final_turn_empty(
    tmp_path: Path,
) -> None:
    from dataclasses import replace

    from app.benchmarks.suites import get_task

    database = Database(tmp_path / "tool_text.db")
    await database.init_db()
    runner = BenchmarkRunner(database=database)
    base_task = get_task("seo_mcp_audit")
    assert base_task is not None
    task = replace(base_task, max_turns=2)
    model = DiscoveredModel(
        id="unsloth:gemma-4-E4B-it-GGUF",
        model_key="gemma-4-E4B-it-GGUF",
        display_name="gemma-4-E4B-it-GGUF",
        provider="unsloth",
        model_type="llm",
    )
    turns = iter(
        [
            InferenceResult(
                text="Initial diagnosis from audit.",
                tool_calls=[
                    {
                        "name": "seo_get_page_audit",
                        "arguments": {"url": "/pricing"},
                    }
                ],
            ),
            InferenceResult(
                text="   ",
                tool_calls=[
                    {
                        "name": "seo_check_core_web_vitals",
                        "arguments": {"url": "/pricing"},
                    }
                ],
            ),
        ]
    )

    class _FakeInference:
        async def stream(
            self,
            _model: DiscoveredModel,
            _messages: list[dict[str, Any]],
            _tools: list[dict[str, Any]] | None = None,
        ) -> InferenceResult:
            return next(turns)

    runner.inference = _FakeInference()  # type: ignore[assignment]
    output, trace, _, _ = await runner._run_tool_task(model, task)
    assert output == "Initial diagnosis from audit."
    assert len(trace) == 2


def test_run_detail_includes_prompts_and_raw_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    db_path = tmp_path / "run_detail_prompts.db"
    database = Database(db_path)

    async def _seed() -> None:
        await database.init_db()
        await database.create_run(
            run_id="run-prompts-1",
            created_at="2026-12-17T18:00:00+02:00",
            status="completed",
            mode="quick",
            execution_provider="unsloth",
            session_name="Prompt Inspector Test",
            selected_models_json='["unsloth:gemma-4-E4B-it-GGUF"]',
            selected_suites_json='["coding"]',
            selected_tasks_json='["coding_bug_fix"]',
            summary_json='{"average_score": 90.0}',
            worker_id="worker-1",
            error=None,
        )
        await database.update_run(
            "run-prompts-1",
            finished_at="2026-12-17T18:01:00+02:00",
        )
        await database.insert_task_result(
            {
                "run_id": "run-prompts-1",
                "model_id": "unsloth:gemma-4-E4B-it-GGUF",
                "provider": "unsloth",
                "model_key": "gemma-4-E4B-it-GGUF",
                "suite_id": "coding",
                "task_id": "coding_bug_fix",
                "task_title": "Thread-safe sliding window rate limiter bug fix",
                "category": "coding",
                "status": "completed",
                "score": 90.0,
                "max_score": 100.0,
                "passed": 1,
                "load_time_ms": 100.0,
                "ttft_ms": 200.0,
                "duration_ms": 1200.0,
                "prompt_tokens": 120,
                "completion_tokens": 80,
                "total_tokens": 200,
                "tokens_per_sec": 66.0,
                "peak_ram_mb": 4000.0,
                "peak_vram_mb": 2000.0,
                "avg_cpu_percent": 15.0,
                "avg_gpu_util_percent": 40.0,
                "raw_output": "def allow(self, key: str) -> bool: ...",
                "tool_trace_json": "[]",
                "score_breakdown_json": '{"correctness": 90}',
                "error": None,
                "created_at": "2026-12-17T18:01:00+02:00",
            }
        )

    asyncio.run(_seed())
    reopened = Database(db_path)
    local_runner = BenchmarkRunner(database=reopened)
    monkeypatch.setattr(routes, "benchmark_runner", local_runner)
    monkeypatch.setattr(settings, "auth_password", "")

    with TestClient(app_main.app) as client:
        resp = client.get("/api/benchmarks/runs/run-prompts-1")
        assert resp.status_code == 200
        payload = resp.json()
        assert len(payload["task_results"]) == 1
        item = payload["task_results"][0]
        assert "You are a careful engineer." in item["system_prompt"]
        assert "SlidingWindowRateLimiter" in item["user_prompt"]
        assert item["raw_output"] == "def allow(self, key: str) -> bool: ..."


async def _async_val(value: Any) -> Any:
    return value
