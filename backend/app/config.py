"""Application configuration loaded from the environment with a BENCH_ prefix."""

from __future__ import annotations

import shutil
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


def detect_lms_cli() -> str:
    """Locate the LM Studio CLI, falling back to its default Windows install path."""
    return shutil.which("lms") or str(Path.home() / ".lmstudio" / "bin" / "lms.exe")


def detect_ollama_cli() -> str:
    """Locate the Ollama CLI, falling back to the command name on PATH."""
    return shutil.which("ollama") or "ollama"


class Settings(BaseSettings):
    """Runtime settings for endpoints, CLI paths, storage, and CORS."""

    model_config = SettingsConfigDict(env_prefix="BENCH_", extra="ignore")

    ollama_base_url: str = "http://localhost:11434"
    lmstudio_base_url: str = "http://localhost:1234"
    lms_cli_path: str = detect_lms_cli()
    ollama_cli_path: str = detect_ollama_cli()
    db_path: Path = Path(__file__).resolve().parent.parent / "data" / "benchmarks.db"
    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]


settings = Settings()
