"""Supabase JWT verification middleware and owner_id dependency."""

from __future__ import annotations

import os
import time
from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from supabase import Client, create_client

_PUBLIC_PATHS = {"/health", "/ws/agent-activity"}
_supabase_client: Client | None = None

# Cache verified tokens for 60 seconds to avoid hammering Supabase auth on
# every request. Key: token string. Value: (owner_id, expiry_timestamp).
_token_cache: dict[str, tuple[str, float]] = {}
_TOKEN_CACHE_TTL = 60  # seconds


def _get_supabase_client() -> Client:
    """Create/reuse a singleton Supabase client for JWT verification.

    Uses service-role credentials on the backend only; never expose these to
    frontend code.
    """
    global _supabase_client
    if _supabase_client is None:
        supabase_url = os.getenv("SUPABASE_URL")
        service_role_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        if not supabase_url or not service_role_key:
            raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required")
        _supabase_client = create_client(supabase_url, service_role_key)
    return _supabase_client


async def verify_jwt(request: Request, call_next: Any):
    """HTTP middleware that verifies bearer JWT and stores owner_id on request state."""

    # Let CORS preflight requests pass through untouched.
    if request.method == "OPTIONS":
        return await call_next(request)

    # Health check remains intentionally public.
    if request.url.path in _PUBLIC_PATHS:
        return await call_next(request)

    # Expect Authorization: Bearer <jwt>
    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        return JSONResponse(
            status_code=401,
            content={"detail": "Missing or invalid Authorization header"},
        )

    token = auth_header.split(" ", 1)[1].strip()
    if not token:
        return JSONResponse(
            status_code=401,
            content={"detail": "Missing or invalid Authorization header"},
        )

    try:
        now = time.time()
        cached = _token_cache.get(token)
        if cached and now < cached[1]:
            request.state.owner_id = cached[0]
        else:
            user = _get_supabase_client().auth.get_user(token)
            owner_id = str(user.user.id)
            _token_cache[token] = (owner_id, now + _TOKEN_CACHE_TTL)
            request.state.owner_id = owner_id
    except Exception:
        return JSONResponse(
            status_code=401,
            content={"detail": "Invalid or expired JWT"},
        )

    return await call_next(request)


def verify_ws_token(token: str) -> str:
    """Verify a JWT from a WebSocket query param.

    Returns the owner_id string on success.
    Raises ValueError with a safe message on any failure — deliberately not
    HTTPException, which has no meaning inside a WebSocket handler.
    """
    if not token or not token.strip():
        raise ValueError("Missing token")
    try:
        user = _get_supabase_client().auth.get_user(token)
        return str(user.user.id)
    except Exception as exc:
        raise ValueError("Invalid or expired JWT") from exc


def get_owner_id(request: Request) -> str:
    """Dependency helper used by routes to access JWT-derived owner_id."""
    owner_id = getattr(request.state, "owner_id", None)
    if not owner_id:
        raise HTTPException(status_code=401, detail="Invalid or expired JWT")
    return str(owner_id)
