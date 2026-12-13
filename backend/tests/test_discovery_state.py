"""Regression tests for discovery loaded state, fallbacks and concurrency."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.services import discovery


def test_two_tags_of_one_base_model_are_not_conflated() -> None:
    tags = {
        "models": [
            {"name": "llama3:8b"},
            {"name": "llama3:70b"},
        ]
    }
    ps = {"models": [{"name": "llama3:8b"}]}
    models = discovery.parse_ollama_models(tags, ps)
    loaded = {model.model_key for model in models if model.is_loaded}
    assert loaded == {"llama3:8b"}


def test_lmstudio_instance_suffix_marks_model_loaded() -> None:
    listing = [{"modelKey": "qwen2.5-7b-instruct"}]
    running = [{"modelKey": "qwen2.5-7b-instruct@0"}]
    models = discovery.parse_lmstudio_models(listing, running)
    assert len(models) == 1
    assert models[0].is_loaded is True


@pytest.mark.asyncio
async def test_http_v0_fallback_keeps_loaded_state_and_metadata(
    monkeypatch: Any,
) -> None:
    async def failing_cli(*_args: str, **_kwargs: Any) -> str:
        raise RuntimeError("lms CLI unavailable")

    payload = [
        {
            "modelKey": "qwen2.5-7b-instruct",
            "state": "loaded",
            "loadedInstances": 1,
            "sizeBytes": 4_000_000_000,
            "maxContextLength": 32768,
            "quantization": "Q4_K_M",
        }
    ]

    async def fake_api() -> tuple[Any, Any, str, bool]:
        return payload, payload, "api-v0", False

    monkeypatch.setattr(discovery, "run_lms", failing_cli)
    monkeypatch.setattr(discovery, "_discover_lmstudio_via_api", fake_api)

    models, status = await discovery.discover_lmstudio_models()
    assert status.limited is False
    assert len(models) == 1
    assert models[0].is_loaded is True
    assert models[0].quantization == "Q4_K_M"
    assert models[0].max_context_length == 32768


@pytest.mark.asyncio
async def test_v1_fallback_is_marked_limited(monkeypatch: Any) -> None:
    async def failing_cli(*_args: str, **_kwargs: Any) -> str:
        raise RuntimeError("lms CLI unavailable")

    async def fake_api() -> tuple[Any, Any, str, bool]:
        return [{"id": "qwen2.5-7b-instruct"}], {}, "api-v1", True

    monkeypatch.setattr(discovery, "run_lms", failing_cli)
    monkeypatch.setattr(discovery, "_discover_lmstudio_via_api", fake_api)

    models, status = await discovery.discover_lmstudio_models()
    assert status.limited is True
    assert models[0].is_loaded is False


@pytest.mark.asyncio
async def test_ollama_show_calls_run_concurrently(monkeypatch: Any) -> None:
    class FakeResponse:
        def __init__(self, payload: Any) -> None:
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> Any:
            return self._payload

    instances: list[FakeAsyncClient] = []

    class FakeAsyncClient:
        def __init__(self, **_kwargs: Any) -> None:
            self.active = 0
            self.max_active = 0
            instances.append(self)

        async def __aenter__(self) -> FakeAsyncClient:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        async def get(self, path: str) -> FakeResponse:
            if path == "/api/tags":
                return FakeResponse(
                    {"models": [{"name": f"llama3:{index}"} for index in range(10)]}
                )
            return FakeResponse({"models": []})

        async def post(self, _path: str, **_kwargs: Any) -> FakeResponse:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            await asyncio.sleep(0.01)
            self.active -= 1
            return FakeResponse({})

    monkeypatch.setattr(discovery.httpx, "AsyncClient", FakeAsyncClient)
    models, status = await discovery.discover_ollama_models()
    assert len(models) == 10
    assert status.reachable is True
    assert instances[0].max_active > 1
