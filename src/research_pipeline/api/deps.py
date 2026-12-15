"""Shared FastAPI request helpers enforcing token authentication and repository access."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request

from research_pipeline.api.realtime import RealtimeConnectionManager
from research_pipeline.auth import hash_session_token
from research_pipeline.storage.commons_store import CommonsRepository
from research_pipeline.storage.social_store import SocialRepository


def get_bearer_token(request: Request) -> str | None:
    """Parse Bearer token from Authorization header or query param (`?token=` for iframe PDF viewer)."""
    header = request.headers.get("authorization") or ""
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None
    q_token = request.query_params.get("token")
    return q_token.strip() or None if q_token else None


def resolve_user(request: Request, *, required: bool = False) -> tuple[str | None, dict[str, Any] | None]:
    """Derive authenticated user exclusively from validated server-side PostgreSQL session."""
    cfg = request.app.state.settings
    store = request.app.state.ingest_pipeline.store
    token = get_bearer_token(request)
    if not token:
        if required or cfg.auth_required:
            raise HTTPException(
                status_code=401,
                detail=f"Please sign in with your @{cfg.allowed_email_domain} account.",
            )
        return None, None

    profile = store.get_user_by_session_token_hash(hash_session_token(token))
    if not profile:
        raise HTTPException(
            status_code=401,
            detail="Your session expired or was signed out. Please sign in again.",
        )
    if bool(profile.get("is_blocked")):
        reason = str(profile.get("blocked_reason") or "").strip()
        msg = "Your institutional account has been suspended by an administrator."
        if reason:
            msg = f"{msg} Reason: {reason}"
        raise HTTPException(status_code=403, detail=msg)
    return token, {"id": profile["user_id"], "email": profile["email"], "profile": profile}


def resolve_admin_user(request: Request) -> tuple[str, dict[str, Any]]:
    """Require an authenticated user whose institutional role is strictly `admin`."""
    token, user = resolve_user(request, required=True)
    assert token is not None and user is not None
    role = str((user.get("profile") or {}).get("role") or "").strip().lower()
    if role != "admin":
        raise HTTPException(
            status_code=403,
            detail="Administrator role is required to access institutional analytics and monitoring.",
        )
    return token, user


def get_commons_repo(request: Request) -> CommonsRepository:
    """Return CommonsRepository bound to the current active vector store."""
    repo: CommonsRepository = request.app.state.commons_repo
    store = request.app.state.ingest_pipeline.store
    if repo.store is not store:
        repo = CommonsRepository(store)
        request.app.state.commons_repo = repo
    return repo


def get_social_repo(request: Request) -> SocialRepository:
    """Return SocialRepository bound to the current active vector store."""
    repo: SocialRepository | None = getattr(request.app.state, "social_repo", None)
    store = request.app.state.ingest_pipeline.store
    if repo is None or repo.store is not store:
        repo = SocialRepository(store)
        request.app.state.social_repo = repo
    return repo


def get_realtime_manager(request: Request) -> RealtimeConnectionManager:
    """Return shared WebSocket RealtimeConnectionManager."""
    return request.app.state.realtime_manager
