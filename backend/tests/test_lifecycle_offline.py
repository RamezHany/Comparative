"""Regression tests for fail-closed lifecycle state when providers are offline."""

from __future__ import annotations

from typing import Any

import pytest

from app.schemas import LifecycleStatus
from app.services import lifecycle

pytestmark = pytest.mark.asyncio


@pytest.fixture
def manager() -> lifecycle.ModelLifecycleManager:
    return lifecycle.ModelLifecycleManager()


async def test_unreachable_lmstudio_is_not_clean(
    manager: lifecycle.ModelLifecycleManager, monkeypatch: Any
) -> None:
    async def ollama_keys() -> set[str]:
        return set()

    async def lmstudio_keys() -> None:
        return None

    monkeypatch.setattr(manager, "_ollama_loaded_keys", ollama_keys)
    monkeypatch.setattr(manager, "_lmstudio_loaded_keys", lmstudio_keys)

    status = await manager.get_loaded_models()
    assert status.loaded_lmstudio == []
    assert status.unreachable_providers == ["lmstudio"]
    assert status.clean is False


async def test_all_providers_unreachable_is_not_clean(
    manager: lifecycle.ModelLifecycleManager, monkeypatch: Any
) -> None:
    async def unknown() -> None:
        return None

    monkeypatch.setattr(manager, "_ollama_loaded_keys", unknown)
    monkeypatch.setattr(manager, "_lmstudio_loaded_keys", unknown)

    status = await manager.get_loaded_models()
    assert status.clean is False
    assert sorted(status.unreachable_providers) == ["lmstudio", "ollama"]


async def test_unload_all_raises_when_lms_unload_fails(
    manager: lifecycle.ModelLifecycleManager, monkeypatch: Any
) -> None:
    async def loaded() -> LifecycleStatus:
        return LifecycleStatus(clean=True)

    async def failing_lms(*_args: str, **_kwargs: Any) -> str:
        raise RuntimeError("lms unload --all failed: exit code 1")

    monkeypatch.setattr(manager, "get_loaded_models", loaded)
    monkeypatch.setattr(lifecycle, "run_lms", failing_lms)

    with pytest.raises(RuntimeError, match="lms unload"):
        await manager.unload_all(timeout_sec=1.0)


async def test_unload_all_skips_commands_to_unreachable_lmstudio(
    manager: lifecycle.ModelLifecycleManager, monkeypatch: Any
) -> None:
    states = iter(
        [
            LifecycleStatus(
                loaded_ollama=["llama3:8b"],
                unreachable_providers=["lmstudio"],
                clean=False,
            ),
            LifecycleStatus(unreachable_providers=["lmstudio"], clean=False),
        ]
    )
    unloaded: list[str] = []
    lms_calls: list[tuple[str, ...]] = []

    async def loaded() -> LifecycleStatus:
        return next(states)

    async def unload_ollama(key: str) -> None:
        unloaded.append(key)

    async def fake_lms(*args: str, **_kwargs: Any) -> str:
        lms_calls.append(args)
        return ""

    async def fake_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(manager, "get_loaded_models", loaded)
    monkeypatch.setattr(manager, "_unload_ollama_once", unload_ollama)
    monkeypatch.setattr(lifecycle, "run_lms", fake_lms)
    monkeypatch.setattr(lifecycle.asyncio, "sleep", fake_sleep)

    await manager.unload_all(timeout_sec=1.0)
    assert unloaded == ["llama3:8b"]
    assert lms_calls == []


async def test_unload_all_tolerates_missing_lms_when_lmstudio_empty(
    manager: lifecycle.ModelLifecycleManager, monkeypatch: Any
) -> None:
    async def loaded() -> LifecycleStatus:
        return LifecycleStatus(clean=True)

    async def missing_lms(*_args: str, **_kwargs: Any) -> str:
        raise FileNotFoundError("lms")

    async def fake_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(manager, "get_loaded_models", loaded)
    monkeypatch.setattr(lifecycle, "run_lms", missing_lms)
    monkeypatch.setattr(lifecycle.asyncio, "sleep", fake_sleep)

    await manager.unload_all(timeout_sec=1.0)


async def test_unload_all_raises_missing_lms_when_lmstudio_has_loaded_models(
    manager: lifecycle.ModelLifecycleManager, monkeypatch: Any
) -> None:
    async def loaded() -> LifecycleStatus:
        return LifecycleStatus(loaded_lmstudio=["qwen2.5-7b"], clean=False)

    async def missing_lms(*_args: str, **_kwargs: Any) -> str:
        raise FileNotFoundError("lms")

    monkeypatch.setattr(manager, "get_loaded_models", loaded)
    monkeypatch.setattr(lifecycle, "run_lms", missing_lms)

    with pytest.raises(FileNotFoundError):
        await manager.unload_all(timeout_sec=1.0)
