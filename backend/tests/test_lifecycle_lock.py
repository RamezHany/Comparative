"""Regression test for mutual exclusion of lifecycle mutations."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.services import lifecycle

pytestmark = pytest.mark.asyncio


async def test_concurrent_loads_are_serialized(monkeypatch: Any) -> None:
    """Two simultaneous load requests must never leave two models resident."""
    manager = lifecycle.ModelLifecycleManager()
    resident: set[str] = set()
    events: list[str] = []

    async def fake_unload_all(_timeout_sec: float = 30.0) -> None:
        events.append("unload-start")
        await asyncio.sleep(0)
        resident.clear()
        events.append("unload-end")

    async def fake_request(
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> Any:
        events.append("load-start")
        await asyncio.sleep(0)
        assert payload is not None
        resident.add(payload["model"])
        events.append("load-end")
        return {}

    async def fake_keys() -> set[str]:
        return set(resident)

    monkeypatch.setattr(manager, "_unload_all_locked", fake_unload_all)
    monkeypatch.setattr(manager, "_request", fake_request)
    monkeypatch.setattr(manager, "_ollama_loaded_keys", fake_keys)

    await asyncio.gather(
        manager.load_model("ollama", "llama3:8b", timeout_sec=2.0),
        manager.load_model("ollama", "llama3:70b", timeout_sec=2.0),
    )

    assert resident == {"llama3:70b"}
    assert events.count("unload-start") == 2
    # Every load is bracketed by its own unload; no two loads overlap.
    assert events == [
        "unload-start",
        "unload-end",
        "load-start",
        "load-end",
        "unload-start",
        "unload-end",
        "load-start",
        "load-end",
    ]
