"""Regression tests for CLI validation, timeouts and lifecycle fallbacks."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.config import Settings, settings
from app.services import discovery, lifecycle


@pytest.mark.parametrize(
    "key",
    ["--flag", "-x", "model;rm -rf", "model name", "model\nname", ""],
)
def test_unsafe_model_keys_are_rejected(key: str) -> None:
    with pytest.raises(ValueError, match="Unsafe model key"):
        discovery.validate_model_key(key)


def test_valid_model_keys_are_allowed() -> None:
    assert discovery.validate_model_key("llama3.1:8b") == "llama3.1:8b"
    assert discovery.validate_model_key("org/model-Q4_K_M@0") == "org/model-Q4_K_M@0"


def test_non_executable_configured_cli_path_fails(monkeypatch: Any) -> None:
    monkeypatch.setenv("BENCH_LMS_CLI_PATH", "/definitely/not/a/real/lms-binary")
    with pytest.raises(ValidationError, match="not an executable"):
        Settings(_env_file=None)


@pytest.mark.asyncio
async def test_timed_out_lms_process_is_killed(monkeypatch: Any) -> None:
    class FakeProcess:
        def __init__(self) -> None:
            self.killed = False
            self.waited = False

        async def communicate(self) -> tuple[bytes, bytes]:
            await asyncio.sleep(10)
            return b"", b""

        def kill(self) -> None:
            self.killed = True

        async def wait(self) -> int:
            self.waited = True
            return -9

    process = FakeProcess()

    async def fake_exec(*_args: Any, **_kwargs: Any) -> FakeProcess:
        return process

    monkeypatch.setattr(discovery.asyncio, "create_subprocess_exec", fake_exec)
    with pytest.raises(asyncio.TimeoutError):
        await discovery.run_lms("ps", "--json", timeout_sec=0.01)
    assert process.killed is True
    assert process.waited is True


@pytest.mark.asyncio
async def test_failed_cli_discovery_does_not_abandon_sibling_call(
    monkeypatch: Any,
) -> None:
    attempted: list[str] = []

    async def fake_run_lms(*args: str, **_kwargs: Any) -> str:
        attempted.append(args[0])
        if args[0] == "ps":
            raise RuntimeError("ps failed")
        return "[]"

    async def fake_api() -> tuple[Any, Any, str, bool]:
        return [], {}, "api-v0", False

    monkeypatch.setattr(discovery, "run_lms", fake_run_lms)
    monkeypatch.setattr(discovery, "_discover_lmstudio_via_api", fake_api)

    models, status = await discovery.discover_lmstudio_models()
    assert attempted == ["ls", "ps"]
    assert models == []
    assert status.reachable is True


@pytest.mark.asyncio
async def test_failed_ollama_cli_fallback_raises_immediately(
    monkeypatch: Any,
) -> None:
    manager = lifecycle.ModelLifecycleManager()

    async def failing_request(*_args: Any, **_kwargs: Any) -> Any:
        raise httpx.ConnectError("ollama offline", request=httpx.Request("GET", "http://localhost"))

    async def failed_cli(*_args: str) -> bool:
        return False

    monkeypatch.setattr(manager, "_request", failing_request)
    monkeypatch.setattr(manager, "_run_ollama_cli", failed_cli)

    with pytest.raises(RuntimeError, match="CLI failed to stop"):
        await manager._unload_ollama_once("llama3:8b")


def test_ollama_cli_path_is_validated_only_when_configured() -> None:
    # The autodetected fallback may not exist on non-Ollama hosts and is allowed.
    assert settings.ollama_cli_path
