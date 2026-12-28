"""Local authentication, password hashing, and HMAC-signed session tokens.

Uses Python stdlib only (PBKDF2-SHA256 + HMAC-SHA256) so it runs smoothly
on any Python version including 3.15 without compiled C dependencies.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any, Optional

from app.core.config import TOKEN_SECRET, TOKEN_TTL_SECONDS


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, salt, expected_hex = stored_hash.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        actual = hash_password(password, salt).split("$", 2)[2]
        return hmac.compare_digest(actual, expected_hex)
    except ValueError:
        return False


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_access_token(payload: dict[str, Any], ttl_seconds: int = TOKEN_TTL_SECONDS) -> str:
    now = int(time.time())
    claims = {**payload, "iat": now, "exp": now + ttl_seconds}
    body = _b64url_encode(json.dumps(claims, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(TOKEN_SECRET.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> Optional[dict[str, Any]]:
    try:
        body, sig_b64 = token.split(".", 1)
        expected_sig = hmac.new(
            TOKEN_SECRET.encode("utf-8"), body.encode("ascii"), hashlib.sha256
        ).digest()
        if not hmac.compare_digest(_b64url_encode(expected_sig), sig_b64):
            return None
        raw_payload = _b64url_decode(body).decode("utf-8")
        # Support both Python JSON payload and Java Control Plane pipe-delimited payload
        if raw_payload.startswith("{"):
            claims = json.loads(raw_payload)
        else:
            fields = raw_payload.split("|")
            if len(fields) != 5:
                return None
            claims = {
                "sub": fields[0],
                "tenant_id": fields[1],
                "role": fields[2],
                "iat": int(fields[3]),
                "exp": int(fields[4]),
            }
        if int(claims.get("exp", 0)) < int(time.time()):
            return None
        return claims
    except Exception:
        return None


def hash_mcp_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_mcp_token() -> tuple[str, str]:
    raw = f"ecip_mcp_{secrets.token_urlsafe(24)}"
    return raw, hash_mcp_token(raw)
