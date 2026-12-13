"""Tests for optional session authentication and active-run reconnect support."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.api import routes
from app.benchmarks.runner import BenchmarkRunner
from app.config import settings
from app.db import Database
from app.schemas import DiscoveredModel, LifecycleStatus, ProviderStatus
from app.services import auth as auth_service

_TIMESTAMP = "2026-12-12T10:00:00+00:00"


@pytest.fixture
def client(tmp_path: Any, monkeypatch: Any) -> Any:
    """Build an API client with a temporary database and stubbed local providers."""
    monkeypatch.setattr(settings, "auth_username", "")
    monkeypatch.setattr(settings, "auth_password", "")
    monkeypatch.setattr(settings, "auth_secret", "test-only-secret-key")
    monkeypatch.setattr(settings, "auth_cookie_name", "bench_session")
    monkeypatch.setattr(settings, "auth_token_ttl_sec", 604800)

    database = Database(tmp_path / "benchmarks.db")

    async def fake_init_db() -> None:
        await database.init_db()

    async def fake_discover(
        include_embeddings: bool = False,
    ) -> tuple[list[DiscoveredModel], dict[str, ProviderStatus]]:
        model = DiscoveredModel(
            id="ollama:llama3.1:8b",
            provider="ollama",
            model_key="llama3.1:8b",
            display_name="llama3.1:8b",
            model_type="llm",
        )
        return [model], {
            "ollama": ProviderStatus(reachable=True, model_count=1, source="api")
        }

    async def fake_loaded() -> LifecycleStatus:
        return LifecycleStatus(clean=True)

    async def fake_load(provider: str, model_key: str) -> float:
        return 12.5

    async def fake_unload(provider: str, model_key: str) -> None:
        return None

    async def fake_unload_all() -> None:
        return None

    monkeypatch.setattr(app_main, "init_db", fake_init_db)
    monkeypatch.setattr(app_main, "db", database)
    monkeypatch.setattr(routes, "db", database)
    monkeypatch.setattr(routes, "discover_all_models", fake_discover)
    monkeypatch.setattr(routes.lifecycle_manager, "get_loaded_models", fake_loaded)
    monkeypatch.setattr(routes.lifecycle_manager, "load_model", fake_load)
    monkeypatch.setattr(routes.lifecycle_manager, "unload_model", fake_unload)
    monkeypatch.setattr(routes.lifecycle_manager, "unload_all", fake_unload_all)
    monkeypatch.setattr(routes.benchmark_runner, "database", database)
    monkeypatch.setattr(routes.benchmark_runner, "_active_run_id", None)
    monkeypatch.setattr(routes.benchmark_runner, "_history", defaultdict(list))

    with TestClient(app_main.app) as test_client:
        yield test_client


def _enable_auth(monkeypatch: Any) -> None:
    monkeypatch.setattr(settings, "auth_username", "admin")
    monkeypatch.setattr(settings, "auth_password", "correct-password")


def test_no_auth_mode_allows_protected_endpoints_without_login(
    client: TestClient,
) -> None:
    assert client.get("/api/auth/me").json() == {
        "auth_enabled": False,
        "authenticated": True,
        "username": None,
    }
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/hardware/current").status_code == 200
    assert client.get("/api/models?refresh=true").status_code == 200
    assert client.get("/api/lifecycle/status").status_code == 200
    assert (
        client.post(
            "/api/models/load", json={"provider": "ollama", "model_key": "llama3.1:8b"}
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/models/unload",
            json={"provider": "ollama", "model_key": "llama3.1:8b"},
        ).status_code
        == 200
    )
    assert client.post("/api/models/unload-all").status_code == 200
    assert client.get("/api/benchmarks/suites").status_code == 200
    assert client.get("/api/benchmarks/runs").status_code == 200
    assert client.get("/api/benchmarks/runs/active").json()["active"] is False
    assert client.get("/api/benchmarks/leaderboard").status_code == 200


def test_auth_enabled_login_and_logout_flow(
    client: TestClient, monkeypatch: Any
) -> None:
    _enable_auth(monkeypatch)

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json() == {
        "auth_enabled": True,
        "authenticated": False,
        "username": None,
    }
    assert client.get("/api/models").status_code == 401
    assert client.get("/api/benchmarks/runs/active").status_code == 401
    assert client.get("/api/health").status_code == 200

    wrong = client.post(
        "/api/auth/login", json={"username": "admin", "password": "wrong-password"}
    )
    assert wrong.status_code == 401
    assert client.get("/api/models").status_code == 401

    login = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "correct-password"},
    )
    assert login.status_code == 200
    payload = login.json()
    assert payload["auth_enabled"] is True
    assert payload["authenticated"] is True
    assert payload["username"] == "admin"
    assert "token" not in payload
    token = client.cookies.get(settings.auth_cookie_name)
    assert token
    set_cookie = login.headers["set-cookie"].lower()
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie
    assert "path=/" in set_cookie
    csrf = client.cookies.get("bench_csrf")
    assert csrf

    assert client.get("/api/models").status_code == 200
    assert client.get("/api/benchmarks/runs/active").status_code == 200
    assert client.get("/api/auth/me").json()["authenticated"] is True

    logout = client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    assert logout.status_code == 200
    assert logout.json() == {
        "auth_enabled": True,
        "authenticated": False,
        "username": None,
    }
    assert client.get("/api/models").status_code == 401


def test_bearer_token_is_accepted_but_query_token_is_ignored(
    client: TestClient, monkeypatch: Any
) -> None:
    _enable_auth(monkeypatch)
    token = auth_service.create_token("admin")

    client.cookies.clear()
    assert client.get(f"/api/models?token={token}").status_code == 401

    client.cookies.clear()
    response = client.get("/api/models", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200


def test_token_signature_and_expiry_validation(monkeypatch: Any) -> None:
    monkeypatch.setattr(settings, "auth_username", "admin")
    monkeypatch.setattr(settings, "auth_secret", "test-only-secret-key")
    monkeypatch.setattr(settings, "auth_token_ttl_sec", 604800)

    token = auth_service.create_token("admin")
    assert auth_service.verify_token(token) == "admin"
    assert auth_service.verify_token(token + "x") is None
    assert auth_service.verify_token("malformed") is None
    assert auth_service.verify_token(None) is None

    monkeypatch.setattr(settings, "auth_token_ttl_sec", -1)
    assert auth_service.verify_token(auth_service.create_token("admin")) is None
    monkeypatch.setattr(settings, "auth_token_ttl_sec", 604800)
    monkeypatch.setattr(settings, "auth_secret", "a-different-secret")
    assert auth_service.verify_token(token) is None


@pytest.mark.asyncio
async def test_stale_runs_and_run_events_persist(tmp_path: Any) -> None:
    database = Database(tmp_path / "persistence.db")
    await database.init_db()
    for run_id, status in (("orphan", "running"), ("finished", "completed")):
        await database.create_run(
            run_id=run_id,
            created_at=_TIMESTAMP,
            status=status,
            mode="full",
            selected_models_json="[]",
            selected_suites_json="[]",
        )

    assert await database.get_run_events("orphan") == []
    event_id = await database.insert_run_event(
        run_id="orphan",
        event="model_loading",
        timestamp=_TIMESTAMP,
        data_json='{"model_id": "ollama:llama3.1:8b"}',
    )
    assert event_id > 0
    events = await database.get_run_events("orphan")
    assert len(events) == 1
    assert events[0]["event"] == "model_loading"
    assert json.loads(events[0]["data_json"])["model_id"] == "ollama:llama3.1:8b"

    interrupted = await database.mark_stale_running_runs_interrupted(
        finished_at=_TIMESTAMP, error_msg="Run interrupted by server restart"
    )
    assert interrupted == 1
    orphan = await database.get_run("orphan")
    assert orphan is not None
    assert orphan["status"] == "interrupted"
    assert orphan["error"] == "Run interrupted by server restart"
    finished = await database.get_run("finished")
    assert finished is not None and finished["status"] == "completed"
    assert (
        await database.mark_stale_running_runs_interrupted(
            finished_at=_TIMESTAMP, error_msg="Run interrupted by server restart"
        )
        == 0
    )


@pytest.mark.asyncio
async def test_active_run_replays_persisted_events_after_tab_close(
    client: TestClient, monkeypatch: Any, tmp_path: Any
) -> None:
    database = Database(tmp_path / "active-run.db")
    await database.init_db()
    run_id = "reconnect-run"
    await database.create_run(
        run_id=run_id,
        created_at=_TIMESTAMP,
        status="running",
        mode="full",
        selected_models_json='["ollama:llama3.1:8b"]',
        selected_suites_json="[]",
    )
    runner = BenchmarkRunner(database=database)
    monkeypatch.setattr(routes, "benchmark_runner", runner)
    await runner._emit(run_id, "model_loading", {"model_id": "ollama:llama3.1:8b"})
    await runner._emit(
        run_id, "task_completed", {"task_id": "coding_bug_fix", "score": 90}
    )
    runner._active_run_id = run_id

    # Closing the tab drops the in-memory timeline; the database still has it.
    runner._history.clear()
    assert len(await database.get_run_events(run_id)) == 2

    replayed: list[str] = []
    async for event in runner.subscribe(run_id):
        replayed.append(event.event)
        if len(replayed) == 2:
            break
    assert replayed == ["model_loading", "task_completed"]

    response = client.get("/api/benchmarks/runs/active")
    assert response.status_code == 200
    payload = response.json()
    assert payload["active"] is True
    assert payload["run"]["id"] == run_id
    assert payload["run"]["status"] == "running"
    assert [event["event"] for event in payload["events"]] == [
        "model_loading",
        "task_completed",
    ]
    assert payload["events"][1]["data"]["score"] == 90
