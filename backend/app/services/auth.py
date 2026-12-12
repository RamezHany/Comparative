"""Stateless HMAC-signed session tokens and the API authentication dependency."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from fastapi import HTTPException, Request

from app.config import settings


def _sign(payload: str) -> str:
    """Sign the encoded payload with the configured shared secret."""
    digest = hmac.new(
        settings.auth_secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    )
    return digest.hexdigest()


def _encode_payload(claims: dict[str, Any]) -> str:
    raw = json.dumps(claims, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _decode_payload(payload: str) -> str:
    padding = "=" * (-len(payload) % 4)
    return base64.urlsafe_b64decode(payload + padding).decode("utf-8")


def create_token(username: str) -> str:
    """Build a `base64url(payload).signature` token for the given username."""
    claims = {
        "sub": username,
        "exp": int(time.time() + settings.auth_token_ttl_sec),
    }
    payload = _encode_payload(claims)
    return f"{payload}.{_sign(payload)}"


def verify_token(token: str | None) -> str | None:
    """Return the token's username when the signature and expiry are valid."""
    if not token:
        return None
    try:
        payload, signature = token.rsplit(".", 1)
    except ValueError:
        return None
    if not hmac.compare_digest(signature, _sign(payload)):
        return None
    try:
        claims = json.loads(_decode_payload(payload))
    except (ValueError, TypeError):
        return None
    if not isinstance(claims, dict):
        return None
    subject = claims.get("sub")
    expiration = claims.get("exp")
    if not isinstance(subject, str) or not isinstance(expiration, (int, float)):
        return None
    if isinstance(expiration, bool) or expiration <= time.time():
        return None
    if not hmac.compare_digest(subject, settings.auth_username):
        return None
    return subject


def verify_credentials(username: str, password: str) -> bool:
    """Compare submitted credentials to the configured pair in constant time."""
    valid_username = hmac.compare_digest(username, settings.auth_username)
    valid_password = hmac.compare_digest(password, settings.auth_password)
    return valid_username and valid_password


def token_candidates(request: Request) -> list[str]:
    """Collect cookie, Bearer header, and query-string token sources in order."""
    candidates: list[str] = []
    cookie = request.cookies.get(settings.auth_cookie_name)
    if cookie:
        candidates.append(cookie)
    authorization = request.headers.get("Authorization", "")
    if authorization.lower().startswith("bearer "):
        bearer = authorization[7:].strip()
        if bearer:
            candidates.append(bearer)
    query_token = request.query_params.get("token")
    if query_token:
        candidates.append(query_token)
    return candidates


def authenticated_username(request: Request) -> str | None:
    """Return the username of the first valid session token on the request."""
    for token in token_candidates(request):
        username = verify_token(token)
        if username is not None:
            return username
    return None


async def require_auth(request: Request) -> None:
    """Allow all requests when auth is off; otherwise demand a valid session."""
    if not settings.auth_enabled:
        return
    if authenticated_username(request) is None:
        raise HTTPException(status_code=401, detail="Authentication required")
