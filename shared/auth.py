"""Shared cryptographic authentication (PBKDF2 + HMAC-SHA256 JWT) & service config."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

JWT_SECRET = os.environ.get("FLEET_JWT_SECRET", "fleetguard-stage-2026-jwt-hmac-secret-key")
INTERNAL_SYNC_KEY = os.environ.get("FLEET_INTERNAL_KEY", "fleetguard-internal-sync-2026")
OWNER_SERVICE_URL = os.environ.get("OWNER_SERVICE_URL", "http://127.0.0.1:8000")
DRIVER_SERVICE_URL = os.environ.get("DRIVER_SERVICE_URL", "http://127.0.0.1:8002")
MQTT_HOST = os.environ.get("MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))

_bearer = HTTPBearer(auto_error=False)


def hash_password(password: str, salt: str | None = None) -> str:
    """Return salted PBKDF2-HMAC-SHA256 password digest."""
    s = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), s.encode("utf-8"), 120_000)
    return f"pbkdf2_sha256${s}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify plaintext password against stored PBKDF2 hash in constant time."""
    try:
        algo, salt, digest_hex = stored_hash.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
        return hmac.compare_digest(candidate.hex(), digest_hex)
    except Exception:
        return False


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def create_jwt(payload: dict[str, Any], ttl_seconds: int = 86_400) -> str:
    """Create an HMAC-SHA256 signed JWT token."""
    header = {"alg": "HS256", "typ": "JWT"}
    now = int(time.time())
    body = {**payload, "iat": now, "exp": now + ttl_seconds}
    h_enc = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    b_enc = _b64url_encode(json.dumps(body, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_enc}.{b_enc}".encode("ascii")
    sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_enc}.{b_enc}.{_b64url_encode(sig)}"


def decode_jwt(token: str) -> dict[str, Any]:
    """Verify signature & expiration of a JWT token and return claims."""
    try:
        h_enc, b_enc, s_enc = token.split(".", 2)
        signing_input = f"{h_enc}.{b_enc}".encode("ascii")
        expected_sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
        actual_sig = _b64url_decode(s_enc)
        if not hmac.compare_digest(expected_sig, actual_sig):
            raise ValueError("Invalid token signature")
        claims = json.loads(_b64url_decode(b_enc).decode("utf-8"))
        if int(claims.get("exp", 0)) < int(time.time()):
            raise ValueError("Token expired")
        return claims
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Authentication required: {exc}",
        ) from exc


def require_role(expected_role: str):
    """FastAPI dependency enforcing valid JWT and strict role match."""

    def _checker(
        creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    ) -> dict[str, Any]:
        if not creds or not creds.credentials:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing Bearer token",
            )
        claims = decode_jwt(creds.credentials)
        if claims.get("role") != expected_role:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{expected_role}' required (got '{claims.get('role')}')",
            )
        return claims

    return _checker


def verify_internal_key(request: Request) -> None:
    """Guard internal cross-service sync endpoints."""
    key = request.headers.get("X-Internal-Key")
    if not key or not hmac.compare_digest(key, INTERNAL_SYNC_KEY):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid internal sync key")
