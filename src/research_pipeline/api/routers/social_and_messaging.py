"""FastAPI routes & WebSocket gateway for profiles, live external search, friends, DMs, groups, sharing & notifications."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
import uuid

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
import httpx

from research_pipeline.api.deps import get_commons_repo, get_realtime_manager, get_social_repo, resolve_user
from research_pipeline.api.schemas import (
    ConversationCreateRequest,
    ConversationStateRequest,
    DirectMessageCreateRequest,
    ExtendedProfileUpdateRequest,
    FriendRequestCreate,
    GroupCreateRequest,
    GroupInviteRequest,
    GroupJoinRequestCreate,
    GroupMemberRoleRequest,
    GroupMessageCreateRequest,
    GroupTransferRequest,
    GroupUpdateRequest,
    PublicationCreateRequest,
    SaveExternalPaperRequest,
    ShareCreateRequest,
)
from research_pipeline.auth import hash_session_token
from research_pipeline.mining.external_search import ExternalSearchService
from research_pipeline.sources.base import is_valid_pdf_bytes, sanitize_filename
from research_pipeline.sources.local_library import ingest_local_pdf

logger = logging.getLogger(__name__)
router = APIRouter(tags=["social-messaging-external"])

_ALLOWED_IMAGE_EXTS: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
_ALLOWED_ATTACHMENT_EXTS: dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".json": "application/json",
}
_MAX_IMAGE_BYTES = 5 * 1024 * 1024
_MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024


def _is_valid_image_bytes(ext: str, raw: bytes) -> bool:
    if ext == ".png":
        return raw.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in {".jpg", ".jpeg"}:
        return raw.startswith(b"\xff\xd8\xff")
    if ext == ".webp":
        return len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    return False


def _save_validated_image(cfg: Any, target_dir: Path, filename: str | None, raw: bytes) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext not in _ALLOWED_IMAGE_EXTS:
        raise HTTPException(status_code=400, detail="Upload a .png, .jpg, .jpeg, or .webp image.")
    if not raw or len(raw) > _MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Image exceeds 5 MB limit.")
    if not _is_valid_image_bytes(ext, raw):
        raise HTTPException(status_code=400, detail="Uploaded file header does not match a valid image.")
    cfg.ensure_directories()
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_name = f"{uuid.uuid4().hex}{ext}"
    (target_dir / safe_name).write_bytes(raw)
    return safe_name


def _validate_and_store_attachment(cfg: Any, filename: str | None, raw: bytes) -> dict[str, Any]:
    clean_name = sanitize_filename(Path(filename or "attachment").name, max_length=96)
    ext = Path(filename or "").suffix.lower()
    if ext not in _ALLOWED_ATTACHMENT_EXTS:
        raise HTTPException(
            status_code=400,
            detail="Allowed attachment types: .pdf, .png, .jpg, .jpeg, .webp, .txt, .md, .csv, .json",
        )
    if not raw or len(raw) > _MAX_ATTACHMENT_BYTES:
        raise HTTPException(status_code=413, detail="Attachment exceeds 20 MB limit.")
    if ext == ".pdf" and not is_valid_pdf_bytes(raw):
        raise HTTPException(status_code=400, detail="Uploaded PDF attachment has an invalid PDF header.")
    if ext in _ALLOWED_IMAGE_EXTS and not _is_valid_image_bytes(ext, raw):
        raise HTTPException(status_code=400, detail="Uploaded image attachment has an invalid image header.")
    cfg.ensure_directories()
    cfg.message_attachments_dir.mkdir(parents=True, exist_ok=True)
    disk_name = f"{uuid.uuid4().hex}_{clean_name}{ext if not clean_name.lower().endswith(ext) else ''}"
    stored = cfg.message_attachments_dir / disk_name
    stored.write_bytes(raw)
    return {
        "file_name": Path(filename or disk_name).name[:120],
        "stored_path": str(stored),
        "mime_type": _ALLOWED_ATTACHMENT_EXTS[ext],
        "size_bytes": len(raw),
    }


# ── Feature 1: Profiles, Avatars, Publications & Network Graph ────────────────


@router.get("/users/{user_id}/profile")
def get_user_public_profile(request: Request, user_id: str) -> dict[str, Any]:
    """Return full researcher profile (accepting UUID user_id, member_id, or 'me') with privacy filtering."""
    _, viewer = resolve_user(request, required=False)
    viewer_uid = str(viewer["id"]) if viewer else None
    repo = get_social_repo(request)
    prof = repo.get_full_profile(user_id, viewer_user_id=viewer_uid)
    if not prof:
        raise HTTPException(status_code=404, detail="Researcher profile not found.")
    return prof


@router.put("/users/me/profile")
def update_my_extended_profile(request: Request, body: ExtendedProfileUpdateRequest) -> dict[str, Any]:
    """Update authenticated user's researcher profile, skills, topics, links & privacy settings (never escalates role)."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    current_role = str((user.get("profile") or {}).get("role") or "student").strip().lower()
    if body.role is not None:
        req_role = body.role.strip().lower()
        if req_role != current_role and current_role != "admin":
            raise HTTPException(status_code=403, detail="Ordinary users cannot elevate or alter their institutional role.")

    repo = get_social_repo(request)
    try:
        updated = repo.update_my_profile(
            user_id=str(user["id"]),
            full_name=body.full_name,
            university_id=body.university_id,
            department=body.department,
            batch_year=body.batch_year,
            bio=body.bio,
            homepage_url=body.homepage_url,
            publications_url=body.publications_url,
            interests=body.interests,
            skills=body.skills,
            topics=body.topics,
            privacy_settings=body.privacy_settings,
            new_password=body.new_password,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if body.interests:
        try:
            commons = get_commons_repo(request)
            commons.set_user_interests(
                str(user["id"]),
                interest_slugs=[s.lower() for s in body.interests],
                mark_onboarding_complete=True,
            )
        except ValueError:
            pass
    return updated


@router.post("/users/me/avatar")
async def upload_my_avatar(request: Request, file: UploadFile = File(...)) -> dict[str, Any]:
    """Upload or replace the authenticated user's profile picture."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    cfg = request.app.state.settings
    raw = await file.read()
    safe_name = _save_validated_image(cfg, cfg.avatars_dir, file.filename, raw)
    avatar_url = f"/api/uploads/avatars/{safe_name}"
    return get_social_repo(request).set_avatar_url(user_id=str(user["id"]), avatar_url=avatar_url)


@router.get("/uploads/avatars/{filename}")
def serve_avatar_file(request: Request, filename: str) -> FileResponse:
    cfg = request.app.state.settings
    safe = Path(filename).name
    target = (cfg.avatars_dir / safe).resolve()
    root = cfg.avatars_dir.resolve()
    if root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Avatar image not found.")
    return FileResponse(target, headers={"Cache-Control": "public, max-age=86400"})


@router.get("/uploads/group-images/{filename}")
def serve_group_image_file(request: Request, filename: str) -> FileResponse:
    cfg = request.app.state.settings
    safe = Path(filename).name
    target = (cfg.group_images_dir / safe).resolve()
    root = cfg.group_images_dir.resolve()
    if root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Group cover image not found.")
    return FileResponse(target, headers={"Cache-Control": "public, max-age=86400"})


@router.get("/users/{user_id}/publications")
def list_user_publications(request: Request, user_id: str) -> list[dict[str, Any]]:
    resolve_user(request, required=False)
    return get_social_repo(request).list_publications(user_id)


@router.post("/users/me/publications")
def add_my_publication(request: Request, body: PublicationCreateRequest) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).add_publication(
            user_id=str(user["id"]),
            title=body.title,
            authors=body.authors,
            venue=body.venue,
            published_year=body.published_year,
            doi=body.doi,
            arxiv_id=body.arxiv_id,
            url=body.url,
            paper_id=body.paper_id,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.delete("/users/me/publications/{pub_id}")
def delete_my_publication(request: Request, pub_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        ok = get_social_repo(request).delete_publication(user_id=str(user["id"]), publication_id=pub_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=404, detail="Publication record not found.")
    return {"status": "deleted", "id": pub_id}


@router.get("/users/{user_id}/network")
def get_user_research_network(request: Request, user_id: str) -> dict[str, Any]:
    """Return interactive network graph nodes & edges around a researcher."""
    _, viewer = resolve_user(request, required=False)
    viewer_uid = str(viewer["id"]) if viewer else None
    uid = viewer_uid if (user_id == "me" and viewer_uid) else user_id
    try:
        return get_social_repo(request).get_user_network_graph(uid, viewer_user_id=viewer_uid)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ── Feature 2: External Scholarly Search & Save to Library ────────────────────


@router.get("/search/external")
async def search_external_papers(
    request: Request,
    q: str = Query(default="", max_length=300),
    source: str | None = Query(default=None),
    author: str | None = Query(default=None, max_length=140),
    year_from: int | None = Query(default=None, ge=1800, le=2100),
    year_to: int | None = Query(default=None, ge=1800, le=2100),
    date_from: str | None = Query(default=None, max_length=20),
    date_to: str | None = Query(default=None, max_length=20),
    department: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=15, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    refresh: bool = Query(default=False),
) -> dict[str, Any]:
    """Query OpenAlex, arXiv, Semantic Scholar & local catalog concurrently outside local library."""
    resolve_user(request, required=False)
    svc = getattr(request.app.state, "external_search_service", None) or ExternalSearchService(
        request.app.state.ingest_pipeline.store,
        request.app.state.settings,
    )
    return await svc.search(
        query=q,
        source=source,
        author=author,
        year_from=year_from,
        year_to=year_to,
        date_from=date_from,
        date_to=date_to,
        department=department,
        limit=limit,
        offset=offset,
        refresh=refresh,
    )


@router.get("/search/external/{source}")
async def search_external_by_source(
    request: Request,
    source: str,
    q: str = Query(default="", max_length=300),
    author: str | None = Query(default=None, max_length=140),
    year_from: int | None = Query(default=None, ge=1800, le=2100),
    year_to: int | None = Query(default=None, ge=1800, le=2100),
    date_from: str | None = Query(default=None, max_length=20),
    date_to: str | None = Query(default=None, max_length=20),
    limit: int = Query(default=15, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    refresh: bool = Query(default=False),
) -> dict[str, Any]:
    clean_src = source.strip().lower()
    if clean_src not in {"all", "openalex", "arxiv", "semantic_scholar", "rss"}:
        raise HTTPException(status_code=400, detail=f"Unsupported external search source: {source}")
    return await search_external_papers(
        request=request,
        q=q,
        source=clean_src,
        author=author,
        year_from=year_from,
        year_to=year_to,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
        refresh=refresh,
    )


@router.post("/library/save-external")
async def save_external_paper_to_library(request: Request, body: SaveExternalPaperRequest) -> dict[str, Any]:
    """Persist external scholarly paper metadata to university_library_items & user's saved library (optional OA PDF ingest)."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    uid = str(user["id"])
    cfg = request.app.state.settings
    ingest_pipe = request.app.state.ingest_pipeline
    commons_repo = get_commons_repo(request)

    linked_paper_id: int | None = None
    pdf_downloaded = False
    pdf_warning: str | None = None

    if body.download_pdf and body.open_access_pdf_url and body.open_access_pdf_url.startswith(("http://", "https://")):
        try:
            async with httpx.AsyncClient(timeout=18.0, follow_redirects=True) as client:
                resp = await client.get(body.open_access_pdf_url)
                resp.raise_for_status()
                raw = resp.content
            if is_valid_pdf_bytes(raw) and len(raw) <= cfg.max_upload_mb * 1024 * 1024:
                cfg.ensure_directories()
                safe_stem = sanitize_filename(body.arxiv_id or body.openalex_id or body.title, max_length=72)
                src_dir = body.source if body.source in {"arxiv", "openalex"} else "university_library"
                dest_dir = cfg.papers_dir / src_dir
                dest_dir.mkdir(parents=True, exist_ok=True)
                dest_path = dest_dir / f"{safe_stem}.pdf"
                dest_path.write_bytes(raw)
                meta = ingest_local_pdf(
                    dest_path,
                    cfg.papers_dir,
                    source_name=src_dir,
                    metadata_override={
                        "title": body.title,
                        "title_overridden": True,
                        "authors": body.authors,
                        "published_year": body.published_year,
                        "doi": body.doi,
                        "arxiv_id": body.arxiv_id,
                        "openalex_id": body.openalex_id,
                        "source_url": body.open_access_pdf_url,
                    },
                    copy_to_store=True,
                )
                ing = ingest_pipe.process_paper(meta, owner_user_id=uid, visibility="public", file_size_bytes=len(raw))
                linked_paper_id = ing.paper_id
                pdf_downloaded = True
            else:
                pdf_warning = "Remote URL did not return a valid PDF within size limit; saved citation metadata only."
        except Exception as exc:
            pdf_warning = f"Could not download remote PDF ({exc}); saved citation metadata cleanly."

    item_type = "arxiv" if body.arxiv_id else ("doi" if body.doi else "paper")
    try:
        saved = commons_repo.save_library_item(
            user_id=uid,
            item_type=item_type,
            paper_id=linked_paper_id,
            title=body.title,
            authors=body.authors,
            abstract=body.abstract,
            source=body.source or "external",
            source_url=body.source_url or body.open_access_pdf_url,
            doi=body.doi,
            arxiv_id=body.arxiv_id,
            openalex_id=body.openalex_id,
            department=body.department,
            published_year=body.published_year,
            metadata={
                "open_access_pdf_url": body.open_access_pdf_url,
                "semantic_scholar_id": body.semantic_scholar_id,
                "venue": body.venue,
            },
            private_notes=body.private_notes,
            collection_ids=body.collection_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {**saved, "pdf_downloaded": pdf_downloaded, "pdf_warning": pdf_warning}


# ── Feature 6: Friends Zone, Requests, Mutuals & Blocking ─────────────────────


@router.get("/friends")
def list_my_friends(request: Request) -> list[dict[str, Any]]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_social_repo(request).list_friends(str(user["id"]))


@router.get("/friends/requests")
def list_my_friend_requests(request: Request) -> dict[str, list[dict[str, Any]]]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_social_repo(request).list_friend_requests(str(user["id"]))


@router.post("/friends/requests/{user_id}")
def send_friend_request(request: Request, user_id: str, body: FriendRequestCreate | None = None) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        req_row, notif = get_social_repo(request).send_friend_request(
            sender_user_id=str(user["id"]),
            receiver_user_id=user_id,
            message=body.message if body else None,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if notif:
        get_realtime_manager(request).dispatch_from_sync([user_id], {"type": "notification", "notification": notif})
    return req_row


@router.post("/friends/requests/{request_id}/accept")
def accept_friend_request(request: Request, request_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        res, notif = get_social_repo(request).respond_friend_request(
            user_id=str(user["id"]),
            request_id=request_id,
            accept=True,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if notif:
        get_realtime_manager(request).dispatch_from_sync(
            [str(res["sender_user_id"])],
            {"type": "notification", "notification": notif},
        )
    return res


@router.post("/friends/requests/{request_id}/reject")
def reject_friend_request(request: Request, request_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        res, _ = get_social_repo(request).respond_friend_request(
            user_id=str(user["id"]),
            request_id=request_id,
            accept=False,
        )
        return res
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/friends/requests/{request_id}")
def cancel_friend_request(request: Request, request_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).cancel_friend_request(user_id=str(user["id"]), request_id=request_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/friends/{user_id}")
def unfriend_user(request: Request, user_id: str) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_social_repo(request).unfriend(user_id=str(user["id"]), target_user_id=user_id)


@router.get("/friends/suggestions")
def friend_suggestions(request: Request, limit: int = Query(default=12, ge=1, le=50)) -> list[dict[str, Any]]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_social_repo(request).get_friend_suggestions(str(user["id"]), limit=limit)


@router.get("/friends/mutual/{user_id}")
def mutual_friends(request: Request, user_id: str) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).list_mutual_friends(str(user["id"]), user_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/users/{user_id}/block")
def block_user(request: Request, user_id: str) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).set_block(blocker_user_id=str(user["id"]), blocked_user_id=user_id, block=True)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/users/{user_id}/block")
def unblock_user(request: Request, user_id: str) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).set_block(blocker_user_id=str(user["id"]), blocked_user_id=user_id, block=False)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ── Feature 3: Private 1-to-1 Messaging & Attachments ─────────────────────────


@router.get("/messages/conversations")
def list_my_conversations(
    request: Request,
    archived: bool = Query(default=False),
    q: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_social_repo(request).list_conversations(user_id=str(user["id"]), archived=archived, query=q)


@router.post("/messages/conversations")
def create_or_open_conversation(request: Request, body: ConversationCreateRequest) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).start_or_get_conversation(
            user_id=str(user["id"]),
            target_user_id=body.target_user_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/messages/conversations/{conversation_id}")
def get_conversation_messages(
    request: Request,
    conversation_id: int,
    limit: int = Query(default=80, ge=1, le=200),
    after_id: int | None = Query(default=None, ge=0),
) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).get_conversation_detail(
            conversation_id,
            user_id=str(user["id"]),
            limit=limit,
            after_id=after_id,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/messages/conversations/{conversation_id}/messages")
def send_direct_message_route(
    request: Request,
    conversation_id: int,
    body: DirectMessageCreateRequest,
) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        msg, peers, notif, dedup = get_social_repo(request).send_direct_message(
            conversation_id=conversation_id,
            sender_user_id=str(user["id"]),
            body=body.body,
            content_type=body.content_type,
            shared_payload=body.shared_payload,
            client_msg_id=body.client_msg_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if not dedup:
        rt = get_realtime_manager(request)
        rt.dispatch_from_sync(
            [*peers, str(user["id"])],
            {"type": "dm_message", "conversation_id": conversation_id, "message": msg},
        )
        if notif:
            rt.dispatch_from_sync(peers, {"type": "notification", "notification": notif})
    return msg


@router.post("/messages/conversations/{conversation_id}/attachments")
async def upload_dm_attachment(
    request: Request,
    conversation_id: int,
    file: UploadFile = File(...),
    body: str = Form(default=""),
    client_msg_id: str | None = Form(default=None),
) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    repo = get_social_repo(request)
    # Check participant authorization before storing file
    try:
        repo.get_conversation_detail(conversation_id, user_id=str(user["id"]), limit=1)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    raw = await file.read()
    att = _validate_and_store_attachment(request.app.state.settings, file.filename, raw)
    try:
        msg, peers, notif, dedup = repo.send_direct_message(
            conversation_id=conversation_id,
            sender_user_id=str(user["id"]),
            body=body.strip() or f"Sent attachment: {att['file_name']}",
            content_type="text",
            client_msg_id=client_msg_id,
            attachment=att,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    if not dedup:
        rt = get_realtime_manager(request)
        rt.dispatch_from_sync(
            [*peers, str(user["id"])],
            {"type": "dm_message", "conversation_id": conversation_id, "message": msg},
        )
        if notif:
            rt.dispatch_from_sync(peers, {"type": "notification", "notification": notif})
    return msg


@router.get("/messages/attachments/{attachment_id}")
def download_message_attachment(request: Request, attachment_id: int) -> FileResponse:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        att = get_social_repo(request).get_attachment_for_user(attachment_id, user_id=str(user["id"]))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not att:
        raise HTTPException(status_code=404, detail="Attachment not found.")
    path = Path(str(att["stored_path"])).resolve()
    root = request.app.state.settings.message_attachments_dir.resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="Attachment file missing on server.")
    return FileResponse(
        path,
        media_type=att.get("mime_type") or "application/octet-stream",
        filename=att.get("file_name") or path.name,
    )


@router.post("/messages/conversations/{conversation_id}/read")
def mark_conversation_read(request: Request, conversation_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        res = get_social_repo(request).mark_conversation_read(
            conversation_id=conversation_id,
            user_id=str(user["id"]),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    # Broadcast read receipt to peer
    detail = get_social_repo(request).get_conversation_detail(conversation_id, user_id=str(user["id"]), limit=1)
    peer_uid = (detail.get("peer") or {}).get("user_id")
    if peer_uid:
        get_realtime_manager(request).dispatch_from_sync(
            [str(peer_uid)],
            {"type": "dm_read", "conversation_id": conversation_id, "reader_user_id": str(user["id"]), "last_read_at": res["last_read_at"]},
        )
    return res


@router.patch("/messages/conversations/{conversation_id}")
def update_conversation_state(
    request: Request,
    conversation_id: int,
    body: ConversationStateRequest,
) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).update_conversation_state(
            conversation_id=conversation_id,
            user_id=str(user["id"]),
            archived=body.archived,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.delete("/messages/conversations/{conversation_id}")
def delete_conversation_for_me(request: Request, conversation_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).update_conversation_state(
            conversation_id=conversation_id,
            user_id=str(user["id"]),
            delete_for_self=True,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


# ── Feature 4: Research Groups & Group Chat ───────────────────────────────────


@router.get("/groups")
def list_groups(
    request: Request,
    q: str | None = Query(default=None),
    mine: bool = Query(default=False),
    topic: str | None = Query(default=None),
) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_social_repo(request).list_groups(user_id=str(user["id"]), query=q, mine_only=mine, topic=topic)


@router.post("/groups")
def create_group(request: Request, body: GroupCreateRequest) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).create_group(
            owner_user_id=str(user["id"]),
            name=body.name,
            description=body.description,
            topics=body.topics,
            department=body.department,
            visibility=body.visibility,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/groups/{group_id}")
def get_group_detail(request: Request, group_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).get_group_detail(group_id, user_id=str(user["id"]))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.put("/groups/{group_id}")
def update_group(request: Request, group_id: int, body: GroupUpdateRequest) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).update_group(
            group_id=group_id,
            actor_user_id=str(user["id"]),
            name=body.name,
            description=body.description,
            topics=body.topics,
            department=body.department,
            visibility=body.visibility,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/groups/{group_id}/image")
async def upload_group_cover_image(request: Request, group_id: int, file: UploadFile = File(...)) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    repo = get_social_repo(request)
    try:
        detail = repo.get_group_detail(group_id, user_id=str(user["id"]))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if detail.get("my_role") not in {"owner", "admin"}:
        raise HTTPException(status_code=403, detail="Only group owners or admins can update the cover image.")

    cfg = request.app.state.settings
    raw = await file.read()
    safe_name = _save_validated_image(cfg, cfg.group_images_dir, file.filename, raw)
    return repo.update_group(
        group_id=group_id,
        actor_user_id=str(user["id"]),
        cover_image_url=f"/api/uploads/group-images/{safe_name}",
    )


@router.delete("/groups/{group_id}")
def delete_group(request: Request, group_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).delete_group(group_id=group_id, owner_user_id=str(user["id"]))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/groups/{group_id}/join")
def join_or_request_group(request: Request, group_id: int, body: GroupJoinRequestCreate | None = None) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        res, notifs = get_social_repo(request).join_or_request_group(
            group_id=group_id,
            user_id=str(user["id"]),
            note=body.note if body else None,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    rt = get_realtime_manager(request)
    for n in notifs:
        rt.dispatch_from_sync([str(n["user_id"])], {"type": "notification", "notification": n})
    return res


@router.post("/groups/{group_id}/invite")
def invite_to_group(request: Request, group_id: int, body: GroupInviteRequest) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        inv, notif = get_social_repo(request).invite_to_group(
            group_id=group_id,
            inviter_user_id=str(user["id"]),
            invitee_user_id=body.user_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if notif:
        get_realtime_manager(request).dispatch_from_sync([body.user_id], {"type": "notification", "notification": notif})
    return inv


@router.post("/groups/{group_id}/invitations/{invitation_id}/accept")
def accept_group_invitation(request: Request, group_id: int, invitation_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).respond_group_invitation(
            group_id=group_id,
            invitation_id=invitation_id,
            user_id=str(user["id"]),
            accept=True,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/groups/{group_id}/invitations/{invitation_id}/decline")
def decline_group_invitation(request: Request, group_id: int, invitation_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).respond_group_invitation(
            group_id=group_id,
            invitation_id=invitation_id,
            user_id=str(user["id"]),
            accept=False,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/groups/{group_id}/requests/{request_id}/approve")
def approve_group_join_request(request: Request, group_id: int, request_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        res, notif = get_social_repo(request).review_join_request(
            group_id=group_id,
            request_id=request_id,
            reviewer_user_id=str(user["id"]),
            approve=True,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if notif:
        get_realtime_manager(request).dispatch_from_sync([str(notif["user_id"])], {"type": "notification", "notification": notif})
    return res


@router.post("/groups/{group_id}/requests/{request_id}/reject")
def reject_group_join_request(request: Request, group_id: int, request_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        res, _ = get_social_repo(request).review_join_request(
            group_id=group_id,
            request_id=request_id,
            reviewer_user_id=str(user["id"]),
            approve=False,
        )
        return res
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/groups/{group_id}/leave")
def leave_group(request: Request, group_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).leave_group(group_id=group_id, user_id=str(user["id"]))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/groups/{group_id}/transfer")
def transfer_group_ownership(request: Request, group_id: int, body: GroupTransferRequest) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).transfer_group_ownership(
            group_id=group_id,
            current_owner_id=str(user["id"]),
            new_owner_id=body.new_owner_user_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/groups/{group_id}/members/{member_user_id}/role")
def update_group_member_role(
    request: Request,
    group_id: int,
    member_user_id: str,
    body: GroupMemberRoleRequest,
) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).update_member_role(
            group_id=group_id,
            owner_user_id=str(user["id"]),
            target_user_id=member_user_id,
            role=body.role,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/groups/{group_id}/members/{member_user_id}")
def remove_group_member(request: Request, group_id: int, member_user_id: str) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).remove_group_member(
            group_id=group_id,
            actor_user_id=str(user["id"]),
            target_user_id=member_user_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/groups/{group_id}/messages")
def list_group_messages(
    request: Request,
    group_id: int,
    limit: int = Query(default=80, ge=1, le=200),
    after_id: int | None = Query(default=None, ge=0),
) -> list[dict[str, Any]]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).list_group_messages(
            group_id=group_id,
            user_id=str(user["id"]),
            limit=limit,
            after_id=after_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/groups/{group_id}/messages")
def send_group_message_route(
    request: Request,
    group_id: int,
    body: GroupMessageCreateRequest,
) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        msg, peers, notifs, dedup = get_social_repo(request).send_group_message(
            group_id=group_id,
            sender_user_id=str(user["id"]),
            body=body.body,
            content_type=body.content_type,
            shared_payload=body.shared_payload,
            client_msg_id=body.client_msg_id,
            parent_message_id=body.parent_message_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if not dedup:
        rt = get_realtime_manager(request)
        rt.dispatch_from_sync([*peers, str(user["id"])], {"type": "group_message", "group_id": group_id, "message": msg})
        for n in notifs:
            rt.dispatch_from_sync([str(n["user_id"])], {"type": "notification", "notification": n})
    return msg


@router.post("/groups/{group_id}/attachments")
async def upload_group_attachment(
    request: Request,
    group_id: int,
    file: UploadFile = File(...),
    body: str = Form(default=""),
    client_msg_id: str | None = Form(default=None),
) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    repo = get_social_repo(request)
    try:
        repo.list_group_messages(group_id=group_id, user_id=str(user["id"]), limit=1)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    raw = await file.read()
    att = _validate_and_store_attachment(request.app.state.settings, file.filename, raw)
    msg, peers, notifs, dedup = repo.send_group_message(
        group_id=group_id,
        sender_user_id=str(user["id"]),
        body=body.strip() or f"Shared attachment: {att['file_name']}",
        content_type="text",
        client_msg_id=client_msg_id,
        attachment=att,
    )
    if not dedup:
        rt = get_realtime_manager(request)
        rt.dispatch_from_sync([*peers, str(user["id"])], {"type": "group_message", "group_id": group_id, "message": msg})
        for n in notifs:
            rt.dispatch_from_sync([str(n["user_id"])], {"type": "notification", "notification": n})
    return msg


# ── Feature 5: Internal Content Sharing ───────────────────────────────────────


@router.post("/shares")
def create_share(request: Request, body: ShareCreateRequest) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        res = get_social_repo(request).create_shares(
            sender_user_id=str(user["id"]),
            content_type=body.content_type,
            content_id=body.content_id,
            target_type=body.target_type,
            recipient_user_ids=body.recipient_user_ids,
            conversation_id=body.conversation_id,
            group_id=body.group_id,
            note=body.note,
            payload=body.payload,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    rt = get_realtime_manager(request)
    for ev in res.get("dm_events") or []:
        rt.dispatch_from_sync(
            [*ev["recipients"], str(user["id"])],
            {"type": "dm_message", "conversation_id": ev["message"]["conversation_id"], "message": ev["message"]},
        )
    for ev in res.get("group_events") or []:
        rt.dispatch_from_sync(
            [*ev["recipients"], str(user["id"])],
            {"type": "group_message", "group_id": ev["message"]["group_id"], "message": ev["message"]},
        )
    for n in res.get("notifications") or []:
        rt.dispatch_from_sync([str(n["user_id"])], {"type": "notification", "notification": n})
    return res


@router.get("/shares/received")
def list_received_shares(request: Request, limit: int = Query(default=50, ge=1, le=200)) -> list[dict[str, Any]]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_social_repo(request).list_shares(user_id=str(user["id"]), direction="received", limit=limit)


@router.get("/shares/sent")
def list_sent_shares(request: Request, limit: int = Query(default=50, ge=1, le=200)) -> list[dict[str, Any]]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_social_repo(request).list_shares(user_id=str(user["id"]), direction="sent", limit=limit)


# ── Feature 7: Persistent Notifications ───────────────────────────────────────


@router.get("/notifications")
def list_notifications(
    request: Request,
    unread_only: bool = Query(default=False),
    limit: int = Query(default=40, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_social_repo(request).list_notifications(
        user_id=str(user["id"]),
        unread_only=unread_only,
        limit=limit,
        offset=offset,
    )


@router.post("/notifications/{notification_id}/read")
def mark_notification_read(request: Request, notification_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_social_repo(request).mark_notification_read(
            user_id=str(user["id"]),
            notification_id=notification_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/notifications/read-all")
def mark_all_notifications_read(request: Request) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_social_repo(request).mark_all_notifications_read(user_id=str(user["id"]))


# ── WebSocket Real-Time Gateway ───────────────────────────────────────────────


@router.websocket("/ws/realtime")
async def websocket_realtime(websocket: WebSocket) -> None:
    """Authenticate session token and stream real-time DMs, group chat messages & notifications."""
    token = websocket.query_params.get("token")
    if not token:
        auth_hdr = websocket.headers.get("authorization") or ""
        if auth_hdr.lower().startswith("bearer "):
            token = auth_hdr[7:].strip()

    if not token:
        await websocket.close(code=4401, reason="Authentication token required.")
        return

    store = websocket.app.state.ingest_pipeline.store
    profile = store.get_user_by_session_token_hash(hash_session_token(token))
    if not profile:
        await websocket.close(code=4401, reason="Invalid or expired session token.")
        return

    uid = str(profile["user_id"])
    manager = websocket.app.state.realtime_manager
    await manager.connect(uid, websocket)
    try:
        await websocket.send_json({"type": "connected", "user_id": uid})
        while True:
            payload = await websocket.receive_json()
            if not isinstance(payload, dict):
                continue
            msg_type = payload.get("type")
            if msg_type == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.debug("WebSocket realtime loop closed for %s: %s", uid, exc)
    finally:
        manager.disconnect(uid, websocket)
