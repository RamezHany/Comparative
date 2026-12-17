"""Application configuration loaded from the environment with a BENCH_ prefix."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def detect_lms_cli() -> str:
    """Locate the LM Studio CLI, including the default install path on each OS."""
    on_path = shutil.which("lms")
    if on_path:
        return on_path
    name = "lms.exe" if os.name == "nt" else "lms"
    default_path = Path.home() / ".lmstudio" / "bin" / name
    if default_path.is_file() and os.access(default_path, os.X_OK):
        return str(default_path)
    return "lms"


def detect_ollama_cli() -> str:
    """Locate the Ollama CLI, falling back to the command name on PATH."""
    return shutil.which("ollama") or "ollama"


def detect_unsloth_cli() -> str:
    """Locate the Unsloth CLI, falling back to the command name on PATH."""
    return shutil.which("unsloth") or "unsloth"


BACKEND_ROOT = Path(__file__).resolve().parent.parent

MIN_AUTH_SECRET_LENGTH = 32

# Secrets shipped in templates or previous defaults. They are public, so an
# instance must never accept one when local login is enabled.
PLACEHOLDER_AUTH_SECRETS = frozenset(
    {
        "dev-local-benchmark-secret-key-change-me",
        "change-this-random-secret-key",
        "change-me",
        "change-me-local-llm",
    }
)

_SECRET_HINT = (
    "Generate BENCH_AUTH_SECRET with: "
    'python -c "import secrets; print(secrets.token_urlsafe(48))"'
)


def find_unknown_bench_keys() -> list[str]:
    """List BENCH_ settings present in the environment or env file but unknown."""
    allowed = {f"BENCH_{name.upper()}" for name in Settings.model_fields}
    found = {key for key in os.environ if key.startswith("BENCH_")}
    env_file = BACKEND_ROOT / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            entry = line.strip()
            if not entry or entry.startswith("#") or "=" not in entry:
                continue
            key = entry.split("=", 1)[0].strip()
            if key.startswith("BENCH_"):
                found.add(key)
    return sorted(found - allowed)


def validate_auth_config(username: str, password: str, secret: str) -> None:
    """Reject missing, placeholder or weak secrets when login is enabled."""
    if not (username.strip() and password):
        return
    if not secret.strip():
        raise ValueError(
            f"BENCH_AUTH_SECRET is required when login is enabled. {_SECRET_HINT}"
        )
    if secret in PLACEHOLDER_AUTH_SECRETS:
        raise ValueError(
            "BENCH_AUTH_SECRET still uses a public placeholder value. " + _SECRET_HINT
        )
    if len(secret) < MIN_AUTH_SECRET_LENGTH:
        raise ValueError(
            f"BENCH_AUTH_SECRET must be at least {MIN_AUTH_SECRET_LENGTH} characters. "
            + _SECRET_HINT
        )


class Settings(BaseSettings):
    """Runtime settings for endpoints, CLI paths, storage, CORS, and auth."""

    model_config = SettingsConfigDict(
        env_prefix="BENCH_",
        env_file=BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="forbid",
    )

    ollama_base_url: str = "http://localhost:11434"
    lmstudio_base_url: str = "http://localhost:1234"
    unsloth_base_url: str = "http://localhost:8888"
    unsloth_api_key: str = ""
    lms_cli_path: str = detect_lms_cli()
    ollama_cli_path: str = detect_ollama_cli()
    unsloth_cli_path: str = detect_unsloth_cli()
    db_path: Path = BACKEND_ROOT / "data" / "benchmarks.db"
    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]

    auth_username: str = ""
    auth_password: str = ""
    auth_secret: str = ""
    auth_cookie_name: str = "bench_session"
    # One day limits the value of a leaked session; renewal happens on login.
    auth_token_ttl_sec: int = 86400

    @model_validator(mode="before")
    @classmethod
    def _reject_unknown_env_keys(cls, values: Any) -> Any:
        """Turn a misspelled BENCH_ variable into a clear startup error."""
        unknown = find_unknown_bench_keys()
        if unknown:
            raise ValueError(
                "Unknown BENCH_ setting(s): "
                + ", ".join(unknown)
                + ". Check the variable names in your environment and backend/.env."
            )
        return values

    @model_validator(mode="after")
    def _validate_auth(self) -> Settings:
        """Fail at startup on unsafe auth or CORS settings and normalize relative paths."""
        if not self.db_path.is_absolute():
            self.db_path = BACKEND_ROOT / self.db_path
        if self.auth_token_ttl_sec <= 0:
            raise ValueError("BENCH_AUTH_TOKEN_TTL_SEC must be a positive integer.")
        validate_auth_config(self.auth_username, self.auth_password, self.auth_secret)
        if "*" in self.cors_origins:
            raise ValueError(
                "BENCH_CORS_ORIGINS cannot contain '*' when credentials are enabled. "
                "List the exact origins that may call the dashboard API."
            )
        for field in ("lms_cli_path", "ollama_cli_path", "unsloth_cli_path"):
            if field in self.model_fields_set:
                value = getattr(self, field)
                if shutil.which(value) is None and not (
                    Path(value).is_file() and os.access(value, os.X_OK)
                ):
                    raise ValueError(
                        f"{field} is not an executable command or file: {value!r}"
                    )
        return self

    @property
    def auth_enabled(self) -> bool:
        """Authentication is opt-in and active once credentials are configured."""
        return bool(self.auth_username.strip() and self.auth_password)


settings = Settings()
