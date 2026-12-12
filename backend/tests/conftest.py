"""Test configuration: make the backend package importable from the repository root."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


@pytest.fixture(autouse=True)
def _disable_env_auth_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests isolated from any local backend/.env credentials unless explicitly enabled."""
    from app.config import settings

    monkeypatch.setattr(settings, "auth_username", "")
    monkeypatch.setattr(settings, "auth_password", "")
