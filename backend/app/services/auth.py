"""Session tokens, password verification, login throttling and CSRF helpers."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from fastapi import HTTPException, Request

from app.config import settings

_AUTH_COOKIE_NAME_FALLBACK = "bench_session"
CSRF_COOKIE_NAME = "bench_csrf"
_KDF_NAME = "pbkdf2_sha256"
_KDF_ITERATIONS = 240_000
_REVOKED_TTL_SEC = 7 * 24 * 3600
_LOGIN_MAX_ATTEMPTS = 5
_LOGIN_LOCKOUT_SEC = 60.0

_revoked_jtis: dict[str, float] = {}
_login_failures: dict[tuple[str, str], tuple[int, float]] = {}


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
        "jti": secrets.token_urlsafe(16),
    }
    payload = _encode_payload(claims)
    return f"{payload}.{_sign(payload)}"


def _prune_revoked() -> None:
    now = time.time()
    for jti in [key for key, expiry in _revoked_jtis.items() if expiry <= now]:
        del _revoked_jtis[jti]


def revoke_token(token: str | None) -> None:
    """Revoke a token by jti so it cannot be reused before expiry."""
    if not token:
        return
    try:
        payload, signature = token.rsplit(".", 1)
        if not hmac.compare_digest(signature.encode(), _sign(payload).encode()):
            return
        claims = json.loads(_decode_payload(payload))
    except (ValueError, TypeError, UnicodeDecodeError, binascii.Error):
        return
    if not isinstance(claims, dict):
        return
    jti = claims.get("jti")
    if isinstance(jti, str) and jti:
        _prune_revoked()
        _revoked_jtis[jti] = time.time() + _REVOKED_TTL_SEC


def verify_token(token: str | None) -> str | None:
    """Return the token's username when signature, expiry and revocation are valid."""
    if not token:
        return None
    try:
        payload, signature = token.rsplit(".", 1)
        if not hmac.compare_digest(signature.encode("utf-8"), _sign(payload).encode("utf-8")):
            return None
        claims = json.loads(_decode_payload(payload))
        if not isinstance(claims, dict):
            return None
        subject = claims.get("sub")
        expiration = claims.get("exp")
        jti = claims.get("jti")
        if not isinstance(subject, str) or not isinstance(expiration, (int, float)):
            return None
        if isinstance(expiration, bool) or expiration <= time.time():
            return None
        if not hmac.compare_digest(
            subject.encode("utf-8"), settings.auth_username.encode("utf-8")
        ):
            return None
        if not isinstance(jti, str) or not jti:
            return None
        _prune_revoked()
        if jti in _revoked_jtis:
            return None
        return subject
    except (TypeError, ValueError, UnicodeDecodeError, binascii.Error):
        # Unauthenticated input must never produce a 500.
        return None


def _hash_password(password: str, salt: bytes) -> str:
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _KDF_ITERATIONS
    )
    return f"{_KDF_NAME}${_KDF_ITERATIONS}${base64.urlsafe_b64encode(salt).decode()}${base64.urlsafe_b64encode(digest).decode()}"


def verify_credentials(username: str, password: str) -> bool:
    """Verify credentials in constant time, supporting salted password hashes."""
    valid_username = hmac.compare_digest(
        username.encode("utf-8"), settings.auth_username.encode("utf-8")
    )
    configured = settings.auth_password
    if configured.startswith(f"{_KDF_NAME}$"):
        try:
            _name, iterations, salt_b64, digest_b64 = configured.split("$")
            salt = base64.urlsafe_b64decode(salt_b64)
            expected = base64.urlsafe_b64decode(digest_b64)
            candidate = hashlib.pbkdf2_hmac(
                "sha256", password.encode("utf-8"), salt, int(iterations)
            )
            valid_password = hmac.compare_digest(candidate, expected)
        except (ValueError, TypeError, binascii.Error):
            valid_password = False
    else:
        valid_password = hmac.compare_digest(
            password.encode("utf-8"), configured.encode("utf-8")
        )
    return valid_username and valid_password


def hashed_password(password: str) -> str:
    """Hash a plaintext password for use as BENCH_AUTH_PASSWORD."""
    return _hash_password(password, secrets.token_bytes(16))


def token_candidates(request: Request) -> list[str]:
    """Collect cookie and Bearer token sources; query strings are never accepted."""
    candidates: list[str] = []
    cookie = request.cookies.get(settings.auth_cookie_name)
    if cookie:
        candidates.append(cookie)
    authorization = request.headers.get("Authorization", "")
    if authorization.lower().startswith("bearer "):
        bearer = authorization[7:].strip()
        if bearer:
            candidates.append(bearer)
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


def login_limiter_key(request: Request, username: str) -> tuple[str, str]:
    """Build a per-client and per-username throttle key."""
    client = request.client.host if request.client else "unknown"
    return client, username


def check_login_throttle(key: tuple[str, str]) -> None:
    """Raise 429 while a client is locked out after repeated failures."""
    record = _login_failures.get(key)
    if record is None:
        return
    attempts, locked_until = record
    if attempts >= _LOGIN_MAX_ATTEMPTS and time.monotonic() < locked_until:
        raise HTTPException(
            status_code=429,
            detail="Too many failed login attempts. Try again shortly.",
        )


def record_login_failure(key: tuple[str, str]) -> None:
    """Increment a failure counter with exponential backoff."""
    attempts, _ = _login_failures.get(key, (0, 0.0))
    attempts += 1
    delay = min(_LOGIN_LOCKOUT_SEC * (2 ** min(attempts - _LOGIN_MAX_ATTEMPTS, 3)), 480.0)
    _login_failures[key] = (attempts, time.monotonic() + max(delay, 1.0))
    if len(_login_failures) > 1000:
        _login_failures.clear()


def record_login_success(key: tuple[str, str]) -> None:
    """Clear the failure counter after a successful login."""
    _login_failures.pop(key, None)
