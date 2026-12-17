"""Unit and integration tests for the backend core described in Task 1."""

from __future__ import annotations

import asyncio
import json
import subprocess
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.api import routes
from app.db import Database
from app.schemas import (
    DiscoveredModel,
    HardwareSnapshot,
    LifecycleStatus,
    ProviderStatus,
)
from app.services import discovery, hardware, lifecycle

# Realistic payloads captured from the Ollama HTTP API.
OLLAMA_TAGS = {
    "models": [
        {
            "name": "llama3.1:8b",
            "model": "llama3.1:8b",
            "modified_at": "2026-01-02T10:00:00Z",
            "size": 4_700_000_000,
            "digest": "abc123",
            "details": {
                "family": "llama",
                "families": ["llama"],
                "parameter_size": "8.0B",
                "quantization_level": "Q4_K_M",
                "format": "gguf",
            },
        },
        {
            "name": "nomic-embed-text:latest",
            "model": "nomic-embed-text:latest",
            "size": 274_000_000,
            "details": {
                "family": "bert",
                "parameter_size": "137M",
                "quantization_level": "Q4_0",
            },
        },
    ]
}
OLLAMA_PS = {
    "models": [
        {
            "name": "llama3.1:8b",
            "model": "llama3.1:8b",
            "size": 4_700_000_000,
            "size_vram": 4_600_000_000,
        }
    ]
}
OLLAMA_SHOW = {
    "llama3.1:8b": {
        "details": {
            "family": "llama",
            "parameter_size": "8.0B",
            "quantization_level": "Q4_K_M",
            "format": "gguf",
        },
        "modelinfo": {
            "general.architecture": "llama",
            "general.parameter_count": 8_030_261_248,
            "llama.context_length": 131072,
        },
        "capabilities": ["completion", "tools"],
        "size": 4_700_000_000,
    },
    "nomic-embed-text:latest": {
        "details": {"family": "bert", "parameter_size": "137M"},
        "modelinfo": {
            "general.architecture": "bert",
            "bert.context_length": 8192,
        },
        "capabilities": ["embedding"],
        "size": 274_000_000,
    },
}

# Realistic payloads from `lms ls --json` and `lms ps --json`.
LMS_LIST = {
    "models": [
        {
            "type": "llm",
            "modelKey": "qwen2.5-7b-instruct",
            "displayName": "Qwen2.5 7B Instruct",
            "paramsString": "7.6B",
            "architecture": "qwen2",
            "quantization": {"name": "Q4_K_M"},
            "sizeBytes": 4_500_000_000,
            "maxContextLength": 32768,
            "trainedForToolUse": True,
            "vision": False,
        },
        {
            "type": "embedding",
            "modelKey": "nomic-embed-text",
            "displayName": "Nomic Embed Text",
            "paramsString": "137M",
            "architecture": "bert",
            "quantization": {"name": "Q8_0"},
            "sizeBytes": 270_000_000,
            "maxContextLength": 8192,
            "trainedForToolUse": False,
            "vision": False,
        },
    ]
}
LMS_PS = {
    "models": [
        {
            "modelKey": "qwen2.5-7b-instruct",
            "state": "loaded",
            "instanceReference": "lmstudio-instance-1",
        }
    ]
}


def _task_result(**overrides: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "run_id": "run-1",
        "model_id": "ollama:llama3.1:8b",
        "provider": "ollama",
        "model_key": "llama3.1:8b",
        "suite_id": "reasoning",
        "task_id": "logic-01",
        "task_title": "Logic puzzle",
        "category": "reasoning",
        "status": "completed",
        "score": 8.5,
        "max_score": 10.0,
        "passed": 1,
        "load_time_ms": 1200.0,
        "ttft_ms": 120.0,
        "duration_ms": 3400.0,
        "prompt_tokens": 100,
        "completion_tokens": 50,
        "total_tokens": 150,
        "tokens_per_sec": 14.7,
        "peak_ram_mb": 6000.0,
        "peak_vram_mb": 4700.0,
        "avg_cpu_percent": 33.5,
        "avg_gpu_util_percent": 88.0,
        "raw_output": "answer",
        "tool_trace_json": "[]",
        "score_breakdown_json": "{}",
        "error": None,
        "created_at": "2026-01-02T10:00:00Z",
    }
    result.update(overrides)
    return result


def _telemetry_sample(**overrides: Any) -> dict[str, Any]:
    sample: dict[str, Any] = {
        "run_id": "run-1",
        "model_id": "ollama:llama3.1:8b",
        "task_id": "logic-01",
        "timestamp": "2026-01-02T10:00:00Z",
        "cpu_percent": 25.0,
        "ram_used_mb": 6000.0,
        "vram_used_mb": 4700.0,
        "gpu_util_percent": 80.0,
        "gpu_temp_c": 61.0,
    }
    sample.update(overrides)
    return sample


def _snapshot(cpu: float, ram: float, vram: float, gpu_util: float) -> HardwareSnapshot:
    return HardwareSnapshot(
        timestamp="2026-01-02T10:00:00Z",
        cpu_percent=cpu,
        cpu_cores=8,
        ram_total_mb=32000.0,
        ram_used_mb=ram,
        ram_available_mb=32000.0 - ram,
        ram_percent=ram / 320.0,
        gpu_available=True,
        gpu_name="Test GPU",
        vram_total_mb=8000.0,
        vram_used_mb=vram,
        vram_percent=vram / 80.0,
        gpu_util_percent=gpu_util,
        gpu_temp_c=60.0,
    )


class _FakeResponse:
    def __init__(self, payload: Any) -> None:
        self.payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> Any:
        return self.payload


class _FakeAsyncClient:
    responses: dict[str, Any] = {}

    def __init__(self, **_kwargs: Any) -> None:
        self.calls: list[tuple[Any, ...]] = []

    async def __aenter__(self) -> _FakeAsyncClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def get(self, path: str) -> _FakeResponse:
        self.calls.append(("GET", path))
        return _FakeResponse(type(self).responses[path])

    async def post(self, path: str, json: Any) -> _FakeResponse:
        self.calls.append(("POST", path, json))
        return _FakeResponse(type(self).responses[path][json["name"]])


@pytest.mark.asyncio
async def test_database_roundtrip(tmp_path: Any) -> None:
    database = Database(tmp_path / "nested" / "benchmarks.db")
    await database.init_db()
    assert database.db_path.exists()

    run_id = await database.create_run(
        run_id="run-1",
        created_at="2026-01-02T10:00:00Z",
        status="running",
        mode="single",
        selected_models_json='["ollama:llama3.1:8b"]',
        selected_suites_json='["reasoning"]',
    )
    assert run_id == "run-1"
    created = await database.get_run(run_id)
    assert created is not None
    assert created["status"] == "running"
    assert created["finished_at"] is None

    assert (
        await database.update_run(
            run_id,
            status="completed",
            finished_at="2026-01-02T10:05:00Z",
            summary_json='{"passed": 1}',
        )
        is True
    )
    assert await database.update_run("missing", status="completed") is False
    with pytest.raises(ValueError, match="Unknown benchmark run fields"):
        await database.update_run(run_id, unexpected="value")
    updated = await database.get_run(run_id)
    assert updated is not None
    assert updated["status"] == "completed"
    assert updated["summary_json"] == '{"passed": 1}'

    result_id = await database.insert_task_result(_task_result())
    assert result_id > 0
    with pytest.raises(ValueError, match="Missing task result fields"):
        await database.insert_task_result({"run_id": "run-1"})

    sample_id = await database.insert_telemetry_sample(_telemetry_sample())
    assert sample_id > 0
    with pytest.raises(ValueError, match="Missing telemetry fields"):
        await database.insert_telemetry_sample({"run_id": "run-1"})

    assert [run["id"] for run in await database.list_runs()] == ["run-1"]
    results = await database.get_run_task_results(run_id)
    assert len(results) == 1
    assert results[0]["task_id"] == "logic-01"
    assert results[0]["passed"] == 1
    assert results[0]["score"] == 8.5

    telemetry = await database.get_run_telemetry(run_id)
    assert len(telemetry) == 1
    assert telemetry[0]["gpu_temp_c"] == 61.0
    assert await database.get_run_telemetry(run_id, model_id="missing") == []


def test_hardware_snapshot_real_psutil() -> None:
    snapshot = hardware.get_hardware_snapshot()
    assert isinstance(snapshot.timestamp, str)
    assert snapshot.cpu_cores >= 1
    assert snapshot.ram_total_mb > 0
    assert snapshot.ram_used_mb >= 0
    assert isinstance(snapshot.cpu_percent, float)


def test_hardware_snapshot_parses_mocked_nvidia_smi(monkeypatch: Any) -> None:
    completed = subprocess.CompletedProcess(
        args=["nvidia-smi"],
        returncode=0,
        stdout="NVIDIA RTX 4090, 24564, 1234, 42, 55\n",
        stderr="",
    )
    monkeypatch.setattr(
        hardware.subprocess, "run", lambda *_args, **_kwargs: completed
    )
    snapshot = hardware.get_hardware_snapshot()
    assert snapshot.gpu_available is True
    assert snapshot.gpu_name == "NVIDIA RTX 4090"
    assert snapshot.vram_total_mb == 24564.0
    assert snapshot.vram_used_mb == 1234.0
    assert snapshot.vram_percent == pytest.approx(5.02, abs=0.01)
    assert snapshot.gpu_util_percent == 42.0
    assert snapshot.gpu_temp_c == 55.0


def test_hardware_snapshot_without_nvidia_gpu(monkeypatch: Any) -> None:
    def missing_gpu(*_args: Any, **_kwargs: Any) -> None:
        raise FileNotFoundError("nvidia-smi")

    monkeypatch.setattr(hardware.subprocess, "run", missing_gpu)
    snapshot = hardware.get_hardware_snapshot()
    assert snapshot.gpu_available is False
    assert snapshot.gpu_name is None
    assert snapshot.vram_used_mb is None
    assert snapshot.gpu_util_percent is None


@pytest.mark.asyncio
async def test_hardware_sampler_collects_and_summarizes(monkeypatch: Any) -> None:
    snapshots = iter(
        [
            _snapshot(cpu=20.0, ram=1000.0, vram=100.0, gpu_util=10.0),
            _snapshot(cpu=40.0, ram=3000.0, vram=500.0, gpu_util=90.0),
        ]
    )
    monkeypatch.setattr(
        hardware, "get_hardware_snapshot", lambda: next(snapshots)
    )
    sampler = hardware.HardwareSampler(interval_sec=0.5)
    sampler.sample()
    sampler.sample()
    summary = sampler.summary()
    assert summary["peak_ram_mb"] == 3000.0
    assert summary["peak_vram_mb"] == 500.0
    assert summary["avg_cpu_percent"] == 30.0
    assert summary["avg_gpu_util_percent"] == 50.0

    empty = hardware.HardwareSampler()
    assert empty.summary()["peak_ram_mb"] == 0.0


def test_parse_ollama_models_from_real_payloads() -> None:
    models = discovery.parse_ollama_models(OLLAMA_TAGS, OLLAMA_PS, OLLAMA_SHOW)
    assert len(models) == 2

    llm = models[0]
    assert llm.id == "ollama:llama3.1:8b"
    assert llm.provider == "ollama"
    assert llm.model_type == "llm"
    assert llm.is_loaded is True
    assert llm.params == "8.0B"
    assert llm.quantization == "Q4_K_M"
    assert llm.architecture == "llama"
    assert llm.max_context_length == 131072
    assert llm.trained_for_tool_use is True
    assert llm.vision is False
    assert "tools" in llm.capabilities

    embedding = models[1]
    assert embedding.id == "ollama:nomic-embed-text:latest"
    assert embedding.model_type == "embedding"
    assert embedding.is_loaded is False
    assert embedding.max_context_length == 8192
    assert "embedding" in embedding.capabilities


@pytest.mark.asyncio
async def test_discover_ollama_models_calls_all_endpoints(monkeypatch: Any) -> None:
    class Client(_FakeAsyncClient):
        responses = {
            "/api/tags": OLLAMA_TAGS,
            "/api/ps": OLLAMA_PS,
            "/api/show": OLLAMA_SHOW,
        }

    monkeypatch.setattr(discovery.httpx, "AsyncClient", Client)
    models, status = await discovery.discover_ollama_models()
    assert status.reachable is True
    assert status.source == "api"
    assert status.model_count == 2
    assert {model.model_key for model in models} == {
        "llama3.1:8b",
        "nomic-embed-text:latest",
    }


@pytest.mark.asyncio
async def test_discover_ollama_models_unreachable(monkeypatch: Any) -> None:
    class Client(_FakeAsyncClient):
        async def get(self, path: str) -> _FakeResponse:
            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(discovery.httpx, "AsyncClient", Client)
    models, status = await discovery.discover_ollama_models()
    assert models == []
    assert status.reachable is False
    assert "connection refused" in (status.error or "")


def test_parse_lmstudio_models_from_cli_payloads() -> None:
    models = discovery.parse_lmstudio_models(LMS_LIST, LMS_PS)
    assert len(models) == 2

    llm = models[0]
    assert llm.id == "lmstudio:qwen2.5-7b-instruct"
    assert llm.display_name == "Qwen2.5 7B Instruct"
    assert llm.model_type == "llm"
    assert llm.params == "7.6B"
    assert llm.architecture == "qwen2"
    assert llm.quantization == "Q4_K_M"
    assert llm.size_bytes == 4_500_000_000
    assert llm.max_context_length == 32768
    assert llm.trained_for_tool_use is True
    assert llm.is_loaded is True
    assert "tools" in llm.capabilities

    embedding = models[1]
    assert embedding.model_type == "embedding"
    assert embedding.is_loaded is False
    assert embedding.quantization == "Q8_0"
    assert "embedding" in embedding.capabilities


def test_decode_cli_json_and_api_fallback_payload() -> None:
    text = 'info: listing models\n[{"modelKey":"local-model","type":"llm"}]\ninfo: done\n'
    assert discovery.decode_cli_json(text) == [
        {"modelKey": "local-model", "type": "llm"}
    ]

    api_payload = {
        "data": [
            {
                "id": "api-model",
                "type": "llm",
                "state": "loaded",
                "maxContextLength": 16384,
            }
        ]
    }
    models = discovery.parse_lmstudio_models(api_payload, {})
    assert models[0].id == "lmstudio:api-model"
    assert models[0].is_loaded is True
    assert discovery.lmstudio_loaded_keys(api_payload, loaded_only=True) == {
        "api-model"
    }


@pytest.mark.asyncio
async def test_discover_lmstudio_models_uses_cli(monkeypatch: Any) -> None:
    async def fake_run_lms(*args: str, **_kwargs: Any) -> str:
        return json.dumps(LMS_LIST if args[0] == "ls" else LMS_PS)

    monkeypatch.setattr(discovery, "run_lms", fake_run_lms)
    models, status = await discovery.discover_lmstudio_models()
    assert status.source == "cli"
    assert status.reachable is True
    assert len(models) == 2
    assert models[0].is_loaded is True


@pytest.mark.asyncio
async def test_discover_lmstudio_models_falls_back_to_api(monkeypatch: Any) -> None:
    async def missing_cli(*_args: str, **_kwargs: Any) -> str:
        raise FileNotFoundError("lms not installed")

    class Client(_FakeAsyncClient):
        responses = {
            "/api/v0/models": httpx.ConnectError("v0 unavailable"),
            "/v1/models": {
                "data": [{"id": "api-model", "type": "llm", "state": "loaded"}]
            },
        }

        async def get(self, path: str) -> _FakeResponse:
            self.calls.append(("GET", path))
            response = type(self).responses[path]
            if isinstance(response, Exception):
                raise response
            return _FakeResponse(response)

    monkeypatch.setattr(discovery, "run_lms", missing_cli)
    monkeypatch.setattr(discovery.httpx, "AsyncClient", Client)
    models, status = await discovery.discover_lmstudio_models()
    assert status.reachable is True
    assert status.source == "api-v1"
    assert [model.model_key for model in models] == ["api-model"]


@pytest.mark.asyncio
async def test_discover_all_models_filters_embeddings(monkeypatch: Any) -> None:
    async def fake_ollama() -> tuple[list[DiscoveredModel], ProviderStatus]:
        return (
            discovery.parse_ollama_models(OLLAMA_TAGS, OLLAMA_PS, OLLAMA_SHOW),
            ProviderStatus(reachable=True, model_count=2, source="api"),
        )

    async def fake_lmstudio() -> tuple[list[DiscoveredModel], ProviderStatus]:
        return (
            discovery.parse_lmstudio_models(LMS_LIST, LMS_PS),
            ProviderStatus(reachable=True, model_count=2, source="cli"),
        )

    async def fake_unsloth() -> tuple[list[DiscoveredModel], ProviderStatus]:
        return (
            [],
            ProviderStatus(reachable=False, model_count=0, source="http://localhost:8888", error="offline"),
        )

    monkeypatch.setattr(discovery, "discover_ollama_models", fake_ollama)
    monkeypatch.setattr(discovery, "discover_lmstudio_models", fake_lmstudio)
    monkeypatch.setattr(discovery, "discover_unsloth_models", fake_unsloth)

    models, providers = await discovery.discover_all_models()
    assert len(models) == 2
    assert all(model.model_type == "llm" for model in models)
    assert set(providers) == {"ollama", "lmstudio", "unsloth"}

    with_embeddings, _providers = await discovery.discover_all_models(
        include_embeddings=True
    )
    assert len(with_embeddings) == 4


@pytest.mark.asyncio
async def test_load_model_unloads_first_and_verifies_residency(monkeypatch: Any) -> None:
    manager = lifecycle.ModelLifecycleManager()
    calls: list[Any] = []

    async def fake_unload_all() -> None:
        calls.append("unload_all")

    async def fake_keys() -> set[str]:
        calls.append("ollama_keys")
        return {"llama3.1:8b"}

    async def fake_request(
        method: str, path: str, payload: dict[str, Any] | None = None, **_kwargs: Any
    ) -> Any:
        calls.append((method, path, payload))
        return {}

    monkeypatch.setattr(manager, "_unload_all_locked", fake_unload_all)
    monkeypatch.setattr(manager, "_ollama_loaded_keys", fake_keys)
    monkeypatch.setattr(manager, "_request", fake_request)

    load_time_ms = await manager.load_model("ollama", "llama3.1:8b", timeout_sec=2.0)
    assert calls[0] == "unload_all"
    assert (
        "POST",
        "/api/generate",
        {
            "model": "llama3.1:8b",
            "prompt": "",
            "keep_alive": "10m",
            "stream": False,
        },
    ) in calls
    assert calls[-1] == "ollama_keys"
    assert load_time_ms >= 0


@pytest.mark.asyncio
async def test_unload_all_polls_until_clean_and_allows_reclaim(monkeypatch: Any) -> None:
    manager = lifecycle.ModelLifecycleManager()
    states = iter(
        [
            LifecycleStatus(
                loaded_ollama=["llama3.1:8b"],
                loaded_lmstudio=["qwen2.5-7b-instruct"],
                clean=False,
            ),
            LifecycleStatus(
                loaded_ollama=["llama3.1:8b"],
                loaded_lmstudio=["qwen2.5-7b-instruct"],
                clean=False,
            ),
            LifecycleStatus(clean=True),
        ]
    )
    sleeps: list[float] = []
    unloaded: list[tuple[str, str]] = []
    cli_calls: list[tuple[str, ...]] = []

    async def fake_loaded() -> LifecycleStatus:
        return next(states)

    async def fake_unload_ollama(key: str) -> None:
        unloaded.append(("ollama", key))

    async def fake_run_lms(*args: str, **_kwargs: Any) -> str:
        cli_calls.append(args)
        return ""

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(manager, "get_loaded_models", fake_loaded)
    monkeypatch.setattr(manager, "_unload_ollama_once", fake_unload_ollama)
    monkeypatch.setattr(lifecycle, "run_lms", fake_run_lms)
    monkeypatch.setattr(lifecycle.asyncio, "sleep", fake_sleep)

    await manager.unload_all(timeout_sec=5.0)
    assert ("ollama", "llama3.1:8b") in unloaded
    assert any(call == ("unload", "--all") for call in cli_calls)
    assert lifecycle._RECLAMATION_DELAY_SEC in sleeps


@pytest.mark.asyncio
async def test_unload_all_raises_when_memory_cannot_be_freed(monkeypatch: Any) -> None:
    manager = lifecycle.ModelLifecycleManager()

    async def fake_loaded() -> LifecycleStatus:
        return LifecycleStatus(loaded_ollama=["stuck:model"], clean=False)

    async def fake_unload_ollama(_key: str) -> None:
        return None

    async def fake_run_lms(*_args: str, **_kwargs: Any) -> str:
        return ""

    monkeypatch.setattr(manager, "get_loaded_models", fake_loaded)
    monkeypatch.setattr(manager, "_unload_ollama_once", fake_unload_ollama)
    monkeypatch.setattr(lifecycle, "run_lms", fake_run_lms)

    with pytest.raises(RuntimeError, match="could not be unloaded"):
        await manager.unload_all(timeout_sec=0.0)


@pytest.mark.asyncio
async def test_unload_model_verifies_model_is_gone(monkeypatch: Any) -> None:
    manager = lifecycle.ModelLifecycleManager()
    keys = iter([{"llama3.1:8b"}, set()])
    unloaded: list[str] = []

    async def fake_keys() -> set[str]:
        return next(keys)

    async def fake_unload(key: str) -> None:
        unloaded.append(key)

    monkeypatch.setattr(manager, "_ollama_loaded_keys", fake_keys)
    monkeypatch.setattr(manager, "_unload_ollama_once", fake_unload)

    await manager.unload_model("ollama", "llama3.1:8b")
    assert unloaded == ["llama3.1:8b"]


@pytest.fixture
def client(monkeypatch: Any) -> Any:
    async def fake_init_db() -> None:
        return None

    async def fake_discover(
        include_embeddings: bool = False,
    ) -> tuple[list[DiscoveredModel], dict[str, ProviderStatus]]:
        model = DiscoveredModel(
            id="ollama:llama3.1:8b",
            provider="ollama",
            model_key="llama3.1:8b",
            display_name="llama3.1:8b",
            model_type="llm",
            is_loaded=False,
        )
        return (
            [model],
            {
                "ollama": ProviderStatus(reachable=True, model_count=1, source="api"),
                "lmstudio": ProviderStatus(reachable=False, error="offline"),
            },
        )

    async def fake_loaded() -> LifecycleStatus:
        return LifecycleStatus(clean=True)

    async def fake_load(provider: str, model_key: str) -> float:
        return 12.5

    monkeypatch.setattr(app_main, "init_db", fake_init_db)
    monkeypatch.setattr(routes, "discover_all_models", fake_discover)
    monkeypatch.setattr(routes.lifecycle_manager, "get_loaded_models", fake_loaded)
    monkeypatch.setattr(routes.lifecycle_manager, "load_model", fake_load)

    with TestClient(app_main.app) as test_client:
        yield test_client


def test_health_endpoint(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_hardware_current_endpoint(client: TestClient) -> None:
    response = client.get("/api/hardware/current")
    assert response.status_code == 200
    payload = response.json()
    assert payload["cpu_cores"] >= 1
    assert "gpu_available" in payload


def test_models_endpoint(client: TestClient) -> None:
    response = client.get("/api/models?refresh=true")
    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"models", "providers", "lifecycle"}
    assert payload["models"][0]["id"] == "ollama:llama3.1:8b"
    assert payload["providers"]["ollama"]["reachable"] is True
    assert payload["providers"]["lmstudio"]["reachable"] is False
    assert payload["lifecycle"]["clean"] is True


def test_model_load_endpoint(client: TestClient) -> None:
    response = client.post(
        "/api/models/load",
        json={"provider": "ollama", "model_key": "llama3.1:8b"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["action"] == "load"
    assert payload["load_time_ms"] == 12.5
