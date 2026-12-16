"""Regression tests for the local-login signing secret and settings validation."""

from __future__ import annotations

import os
from typing import Any

import pytest
from pydantic import ValidationError

from app.config import (
    MIN_AUTH_SECRET_LENGTH,
    PLACEHOLDER_AUTH_SECRETS,
    Settings,
    find_unknown_bench_keys,
)
from app.services import auth as auth_service

_STRONG_SECRET = "a-very-long-random-secret-value-for-tests-0123456789"


@pytest.fixture(autouse=True)
def _clean_bench_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate these tests from any BENCH_ variables in the host environment."""
    for key in list(os.environ):
        if key.startswith("BENCH_"):
            monkeypatch.delenv(key, raising=False)


def _settings(
    monkeypatch: pytest.MonkeyPatch,
    username: str = "",
    password: str = "",
    secret: str | None = None,
) -> Settings:
    """Build Settings from a controlled environment without reading an env file."""
    if username:
        monkeypatch.setenv("BENCH_AUTH_USERNAME", username)
    if password:
        monkeypatch.setenv("BENCH_AUTH_PASSWORD", password)
    if secret is not None:
        monkeypatch.setenv("BENCH_AUTH_SECRET", secret)
    return Settings(_env_file=None)


@pytest.mark.parametrize("placeholder", sorted(PLACEHOLDER_AUTH_SECRETS))
def test_placeholder_secret_is_rejected(
    monkeypatch: pytest.MonkeyPatch, placeholder: str
) -> None:
    with pytest.raises(ValidationError, match="placeholder"):
        _settings(monkeypatch, "admin", "correct-password", placeholder)


def test_missing_and_short_secrets_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError, match="BENCH_AUTH_SECRET is required"):
        _settings(monkeypatch, "admin", "correct-password")
    with pytest.raises(ValidationError, match=f"at least {MIN_AUTH_SECRET_LENGTH}"):
        _settings(monkeypatch, "admin", "correct-password", "too-short")


def test_strong_secret_is_accepted_when_auth_is_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monkeypatch, secret=_STRONG_SECRET)
    assert settings.auth_enabled is False
    assert settings.auth_secret == _STRONG_SECRET


def test_strong_secret_is_accepted_with_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monkeypatch, "admin", "correct-password", _STRONG_SECRET)
    assert settings.auth_enabled is True
    assert settings.auth_secret == _STRONG_SECRET


def test_unknown_bench_key_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCH_AUTH_SECRETT", "a-secret-that-is-long-enough-1234567890")
    assert find_unknown_bench_keys() == ["BENCH_AUTH_SECRETT"]
    with pytest.raises(ValidationError, match="Unknown BENCH_ setting"):
        Settings(_env_file=None)


def test_forged_token_with_old_public_constant_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A token signed with the retired default must not authenticate."""
    monkeypatch.setattr(auth_service.settings, "auth_username", "admin")
    monkeypatch.setattr(auth_service.settings, "auth_secret", _STRONG_SECRET)
    monkeypatch.setattr(auth_service.settings, "auth_token_ttl_sec", 604800)

    forged = auth_service.create_token("admin")
    original_secret = auth_service.settings.auth_secret
    monkeypatch.setattr(
        auth_service.settings,
        "auth_secret",
        "dev-local-benchmark-secret-key-change-me",
    )
    try:
        token_signed_with_old_secret = auth_service.create_token("admin")
    finally:
        monkeypatch.setattr(auth_service.settings, "auth_secret", original_secret)

    assert auth_service.verify_token(forged) == "admin"
    assert auth_service.verify_token(token_signed_with_old_secret) is None


def test_relative_db_path_resolves_from_backend_root_and_ttl_must_be_positive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import BACKEND_ROOT

    monkeypatch.setenv("BENCH_DB_PATH", "data/custom-bench.db")
    configured = Settings(_env_file=None)
    assert configured.db_path == BACKEND_ROOT / "data" / "custom-bench.db"

    monkeypatch.setenv("BENCH_AUTH_TOKEN_TTL_SEC", "0")
    with pytest.raises(ValidationError, match="positive integer"):
        Settings(_env_file=None)
