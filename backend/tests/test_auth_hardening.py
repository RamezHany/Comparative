"""Regression tests for hardened local login, sessions and token handling."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import main as app_main
from app.api import routes
from app.config import Settings, settings
from app.schemas import DiscoveredModel, LifecycleStatus, ProviderStatus
from app.services import auth as auth_service


@pytest.fixture
def client(tmp_path: Any, monkeypatch: Any) -> Any:
    """API client with a temporary database and stubbed providers."""
    from app.db import Database

    monkeypatch.setattr(settings, "auth_username", "admin")
    monkeypatch.setattr(settings, "auth_password", "correct-password")
    monkeypatch.setattr(settings, "auth_secret", "a-long-random-test-secret-value-123456")
    monkeypatch.setattr(settings, "auth_token_ttl_sec", 3600)
    monkeypatch.setattr(settings, "auth_cookie_name", "bench_session")

    database = Database(tmp_path / "auth-hardening.db")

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
        return [model], {"ollama": ProviderStatus(reachable=True, model_count=1)}

    async def fake_loaded() -> LifecycleStatus:
        return LifecycleStatus(clean=True)

    monkeypatch.setattr(app_main, "init_db", fake_init_db)
    monkeypatch.setattr(app_main, "db", database)
    monkeypatch.setattr(routes, "db", database)
    monkeypatch.setattr(routes, "discover_all_models", fake_discover)
    monkeypatch.setattr(routes.lifecycle_manager, "get_loaded_models", fake_loaded)
    monkeypatch.setattr(routes.benchmark_runner, "database", database)
    monkeypatch.setattr(routes.benchmark_runner, "_active_run_id", None)

    auth_service._revoked_jtis.clear()
    auth_service._login_failures.clear()
    with TestClient(app_main.app) as test_client:
        yield test_client


def _login(client: TestClient) -> None:
    response = client.post(
        "/api/auth/login", json={"username": "admin", "password": "correct-password"}
    )
    assert response.status_code == 200


def test_wrong_subject_and_unknown_username_are_rejected(
    client: TestClient, monkeypatch: Any
) -> None:
    wrong_subject = auth_service.create_token("someone-else")
    client.cookies.clear()
    assert (
        client.get("/api/models", headers={"Authorization": f"Bearer {wrong_subject}"})
    ).status_code == 401

    response = client.post(
        "/api/auth/login", json={"username": "unknown", "password": "correct-password"}
    )
    assert response.status_code == 401


def test_invalid_cookie_is_skipped_in_favour_of_valid_bearer(
    client: TestClient,
) -> None:
    token = auth_service.create_token("admin")
    client.cookies.set(settings.auth_cookie_name, "garbage")
    response = client.get("/api/models", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200


def test_non_ascii_tokens_return_401_not_500(client: TestClient) -> None:
    # verify_token must tolerate arbitrary unauthenticated input without raising.
    assert auth_service.verify_token("töken.é") is None
    assert auth_service.verify_token("töken") is None
    client.cookies.clear()
    response = client.get(
        "/api/models", headers={"Authorization": "Bearer not-a-valid-token"}
    )
    assert response.status_code == 401


def test_logout_revokes_the_presented_token(client: TestClient) -> None:
    _login(client)
    token = client.cookies.get(settings.auth_cookie_name)
    assert token
    csrf = client.cookies.get("bench_csrf")
    assert csrf
    assert client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
    client.cookies.clear()
    assert (
        client.get("/api/models", headers={"Authorization": f"Bearer {token}"})
    ).status_code == 401


def test_mutating_request_requires_csrf_token(client: TestClient) -> None:
    _login(client)
    client.cookies.pop("bench_csrf")
    response = client.post(
        "/api/models/load", json={"provider": "ollama", "model_key": "llama3.1:8b"}
    )
    assert response.status_code == 403

    csrf = auth_service.CSRF_COOKIE_NAME
    client.cookies.set(csrf, "known-csrf-value")
    response = client.post(
        "/api/models/load",
        json={"provider": "ollama", "model_key": "llama3.1:8b"},
        headers={"X-CSRF-Token": "different"},
    )
    assert response.status_code == 403


def test_login_is_rate_limited(client: TestClient) -> None:
    for _ in range(5):
        response = client.post(
            "/api/auth/login", json={"username": "admin", "password": "wrong"}
        )
        assert response.status_code == 401
    throttled = client.post(
        "/api/auth/login", json={"username": "admin", "password": "correct-password"}
    )
    assert throttled.status_code == 429


def test_hashed_password_is_accepted(monkeypatch: Any) -> None:
    hashed = auth_service.hashed_password("correct-password")
    monkeypatch.setattr(settings, "auth_username", "admin")
    monkeypatch.setattr(settings, "auth_password", hashed)
    assert auth_service.verify_credentials("admin", "correct-password") is True
    assert auth_service.verify_credentials("admin", "wrong") is False


def test_wildcard_cors_origin_is_rejected(monkeypatch: Any) -> None:
    monkeypatch.setenv("BENCH_CORS_ORIGINS", '["*"]')
    with pytest.raises(ValidationError, match="cannot contain"):
        Settings(_env_file=None)


def test_secure_cookie_is_set_over_tls(client: TestClient) -> None:
    response = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "correct-password"},
        headers={"X-Forwarded-Proto": "https"},
    )
    assert response.status_code == 200
    assert "secure" in response.headers["set-cookie"].lower()


GET_ROUTES = (
    "/api/hardware/current",
    "/api/models",
    "/api/lifecycle/status",
    "/api/benchmarks/suites",
    "/api/benchmarks/runs",
    "/api/benchmarks/runs/active",
    "/api/benchmarks/runs/missing/stream",
    "/api/benchmarks/leaderboard",
    "/api/finder/installed-fit",
    "/api/finder/search",
)

MUTATING_ROUTES = (
    "/api/models/load",
    "/api/models/unload",
    "/api/models/unload-all",
    "/api/benchmarks/runs",
    "/api/benchmarks/runs/missing/cancel",
    "/api/finder/install",
)


def test_all_protected_routes_require_auth(client: TestClient) -> None:
    client.cookies.clear()
    for path in GET_ROUTES:
        assert client.get(path).status_code == 401, path
    for path in MUTATING_ROUTES:
        assert client.post(path, json={}).status_code == 401, path


def test_safe_get_routes_return_200_after_login(client: TestClient) -> None:
    _login(client)
    for path in (
        "/api/hardware/current",
        "/api/models",
        "/api/lifecycle/status",
        "/api/benchmarks/suites",
        "/api/benchmarks/runs",
        "/api/benchmarks/runs/active",
        "/api/benchmarks/leaderboard",
    ):
        assert client.get(path).status_code == 200, path
