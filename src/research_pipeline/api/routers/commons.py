"""FastAPI endpoints for interests, personalized feed, posts, activity & researcher discovery."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from research_pipeline.api.deps import get_commons_repo, resolve_user
from research_pipeline.api.schemas import (
    ActivityEventRequest,
    CollectionCreateRequest,
    CollectionUpdateRequest,
    CreateCommentRequest,
    CreatePostRequest,
    HidePostRequest,
    InterestOut,
    ReportPostRequest,
    SaveLibraryItemRequest,
    SetInterestsRequest,
    TopicFollowRequest,
    UpdatePostRequest,
    UpdateSavedItemRequest,
)

router = APIRouter(tags=["commons"])


# ── Interests & Onboarding ────────────────────────────────────────────────────


@router.get("/interests", response_model=list[InterestOut])
def list_interests(request: Request) -> list[dict[str, Any]]:
    """Return the seeded list of available research interests."""
    repo = get_commons_repo(request)
    return repo.list_interests()


@router.get("/users/me/interests")
def get_my_interests(request: Request) -> dict[str, Any]:
    """Return authenticated user's selected interests and learned interest weights."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    repo = get_commons_repo(request)
    return repo.get_user_interests(str(user["id"]))


@router.post("/users/me/interests")
def complete_onboarding_interests(request: Request, body: SetInterestsRequest) -> dict[str, Any]:
    """Save initial research interests and mark onboarding completed."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    repo = get_commons_repo(request)
    try:
        return repo.set_user_interests(
            str(user["id"]),
            interest_ids=body.interest_ids,
            interest_slugs=body.interest_slugs,
            mark_onboarding_complete=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/users/me/interests")
def update_my_interests(request: Request, body: SetInterestsRequest) -> dict[str, Any]:
    """Update authenticated user's research interests from profile settings."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    repo = get_commons_repo(request)
    try:
        return repo.set_user_interests(
            str(user["id"]),
            interest_ids=body.interest_ids,
            interest_slugs=body.interest_slugs,
            mark_onboarding_complete=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# ── Automatic Recommendation Policy & Activity Tracking ───────────────────────


@router.get("/recommendations/settings")
def get_recommendation_settings(request: Request) -> dict[str, Any]:
    """Return read-only automatic recommendation ranking parameters for the authenticated user."""
    _, user = resolve_user(request, required=False)
    repo = get_commons_repo(request)
    return repo.get_recommendation_settings(str(user["id"]) if user else None)


@router.post("/activity/events")
def record_activity(request: Request, body: ActivityEventRequest) -> dict[str, Any]:
    """Record user interactions (views, meaningful reads, etc.) strictly for the authenticated user."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    repo = get_commons_repo(request)
    return repo.record_user_activity(
        str(user["id"]),
        action_type=body.action_type,
        target_type=body.target_type,
        target_id=body.target_id,
        metadata=body.metadata,
    )


# ── Personalized Feeds ────────────────────────────────────────────────────────


@router.get("/feed")
def get_feed(
    request: Request,
    section: str = Query(default="for_you"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    q: str | None = Query(default=None),
    paper_id: int | None = Query(default=None),
) -> dict[str, Any]:
    """Return personalized, section-filtered feed independently ranked for the authenticated user."""
    _, user = resolve_user(request, required=False)
    uid = str(user["id"]) if user else None
    repo = get_commons_repo(request)
    return repo.get_feed(
        user_id=uid,
        section=section,
        limit=limit,
        offset=offset,
        query=q,
        paper_id=paper_id,
    )


@router.get("/feed/latest")
def get_feed_latest(request: Request, limit: int = 20, offset: int = 0) -> dict[str, Any]:
    _, user = resolve_user(request, required=False)
    return get_commons_repo(request).get_feed(
        user_id=str(user["id"]) if user else None,
        section="latest",
        limit=max(1, min(limit, 100)),
        offset=max(0, offset),
    )


@router.get("/feed/trending")
def get_feed_trending(request: Request, limit: int = 20, offset: int = 0) -> dict[str, Any]:
    _, user = resolve_user(request, required=False)
    return get_commons_repo(request).get_feed(
        user_id=str(user["id"]) if user else None,
        section="trending",
        limit=max(1, min(limit, 100)),
        offset=max(0, offset),
    )


@router.get("/feed/following")
def get_feed_following(request: Request, limit: int = 20, offset: int = 0) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_commons_repo(request).get_feed(
        user_id=str(user["id"]),
        section="following",
        limit=max(1, min(limit, 100)),
        offset=max(0, offset),
    )


@router.get("/feed/saved")
def get_feed_saved(request: Request, limit: int = 20, offset: int = 0) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_commons_repo(request).get_feed(
        user_id=str(user["id"]),
        section="saved",
        limit=max(1, min(limit, 100)),
        offset=max(0, offset),
    )


@router.get("/feed/not-interested")
def get_feed_not_interested(request: Request, limit: int = 20, offset: int = 0) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_commons_repo(request).get_feed(
        user_id=str(user["id"]),
        section="not_interested",
        limit=max(1, min(limit, 100)),
        offset=max(0, offset),
    )


@router.get("/feed/related")
def get_feed_related(request: Request, limit: int = 20, offset: int = 0) -> dict[str, Any]:
    _, user = resolve_user(request, required=False)
    return get_commons_repo(request).get_feed(
        user_id=str(user["id"]) if user else None,
        section="related",
        limit=max(1, min(limit, 100)),
        offset=max(0, offset),
    )


# ── Posts CRUD & Interactions ─────────────────────────────────────────────────


@router.post("/posts")
def create_post(request: Request, body: CreatePostRequest) -> dict[str, Any]:
    """Create a research post attributed exclusively to the authenticated user."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    repo = get_commons_repo(request)
    try:
        return repo.create_post(
            user_id=str(user["id"]),
            title=body.title,
            body=body.body,
            department=body.department,
            tags=body.tags,
            interest_ids=body.interest_ids,
            paper_id=body.paper_id,
            link_url=body.link_url,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/posts")
def list_posts(
    request: Request,
    section: str = Query(default="for_you"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    q: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    """List research posts (convenience wrapper over personalized feed items)."""
    _, user = resolve_user(request, required=False)
    feed = get_commons_repo(request).get_feed(
        user_id=str(user["id"]) if user else None,
        section=section,
        limit=limit,
        offset=offset,
        query=q,
    )
    return feed["items"]


@router.get("/posts/{post_id}")
def get_post(request: Request, post_id: int) -> dict[str, Any]:
    """Return full post detail + nested comments + author + linked paper."""
    _, user = resolve_user(request, required=False)
    uid = str(user["id"]) if user else None
    post = get_commons_repo(request).get_post_detail(post_id, user_id=uid, record_view=bool(uid))
    if not post:
        raise HTTPException(status_code=404, detail=f"Post #{post_id} not found.")
    return post


@router.put("/posts/{post_id}")
def update_post(request: Request, post_id: int, body: UpdatePostRequest) -> dict[str, Any]:
    """Edit own research post."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).update_post(
            post_id,
            user_id=str(user["id"]),
            title=body.title,
            body=body.body,
            department=body.department,
            tags=body.tags,
            interest_ids=body.interest_ids,
            link_url=body.link_url,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.delete("/posts/{post_id}")
def delete_post(request: Request, post_id: int) -> dict[str, Any]:
    """Delete own research post."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        deleted = get_commons_repo(request).delete_post(post_id, user_id=str(user["id"]))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Post #{post_id} not found.")
    return {"status": "deleted", "post_id": post_id}


@router.post("/posts/{post_id}/upvote")
def upvote_post(request: Request, post_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).toggle_upvote(post_id, user_id=str(user["id"]), upvote=True)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/posts/{post_id}/upvote")
def remove_upvote_post(request: Request, post_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).toggle_upvote(post_id, user_id=str(user["id"]), upvote=False)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/posts/{post_id}/save")
def save_post(request: Request, post_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).toggle_save(post_id, user_id=str(user["id"]), save=True)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/posts/{post_id}/save")
def unsave_post(request: Request, post_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).toggle_save(post_id, user_id=str(user["id"]), save=False)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/posts/{post_id}/comments")
def comment_on_post(request: Request, post_id: int, body: CreateCommentRequest) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).add_comment(
            post_id,
            user_id=str(user["id"]),
            body=body.body,
            parent_comment_id=body.parent_comment_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/posts/{post_id}/share")
def share_post(request: Request, post_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).share_post(post_id, user_id=str(user["id"]))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/posts/{post_id}/hide")
def hide_post(request: Request, post_id: int, body: HidePostRequest | None = None) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).toggle_hide(
            post_id,
            user_id=str(user["id"]),
            hide=True,
            reason=(body.reason if body else "Not interested"),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/posts/{post_id}/hide")
def unhide_post(request: Request, post_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).toggle_hide(post_id, user_id=str(user["id"]), hide=False)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/posts/{post_id}/report")
def report_post(request: Request, post_id: int, body: ReportPostRequest) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).report_post(
            post_id,
            user_id=str(user["id"]),
            reason=body.reason,
            details=body.details,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ── Researchers Discovery & Follows ───────────────────────────────────────────


@router.get("/researchers")
def list_researchers(
    request: Request,
    q: str | None = Query(default=None),
    department: str | None = Query(default=None),
    limit: int = Query(default=40, ge=1, le=150),
) -> list[dict[str, Any]]:
    _, user = resolve_user(request, required=False)
    return get_commons_repo(request).list_researchers(
        user_id=str(user["id"]) if user else None,
        query=q,
        department=department,
        suggested_only=False,
        limit=limit,
    )


@router.get("/researchers/suggested")
def list_suggested_researchers(
    request: Request,
    limit: int = Query(default=8, ge=1, le=50),
) -> list[dict[str, Any]]:
    _, user = resolve_user(request, required=False)
    return get_commons_repo(request).list_researchers(
        user_id=str(user["id"]) if user else None,
        suggested_only=True,
        limit=limit,
    )


@router.get("/researchers/{member_id}")
def get_researcher(request: Request, member_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=False)
    profile = get_commons_repo(request).get_researcher_profile(
        member_id,
        user_id=str(user["id"]) if user else None,
    )
    if not profile:
        raise HTTPException(status_code=404, detail=f"Researcher #{member_id} not found.")
    return profile


@router.post("/researchers/{member_id}/follow")
def follow_researcher(request: Request, member_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).toggle_follow(
            user_id=str(user["id"]),
            target_member_id=member_id,
            follow=True,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/researchers/{member_id}/follow")
def unfollow_researcher(request: Request, member_id: int) -> dict[str, Any]:
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).toggle_follow(
            user_id=str(user["id"]),
            target_member_id=member_id,
            follow=False,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ── F1: Topic Follows ─────────────────────────────────────────────────────────


@router.get("/users/me/topics")
def list_my_followed_topics(request: Request) -> list[dict[str, Any]]:
    """Return topics followed by the authenticated user."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_commons_repo(request).list_followed_topics(str(user["id"]))


@router.post("/users/me/topics/follow")
def follow_topic(request: Request, body: TopicFollowRequest) -> dict[str, Any]:
    """Follow a research topic/tag for the authenticated user."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).toggle_follow_topic(
            user_id=str(user["id"]),
            topic=body.topic,
            follow=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/users/me/topics/follow")
def unfollow_topic(
    request: Request,
    topic: str = Query(..., min_length=2, max_length=80),
) -> dict[str, Any]:
    """Unfollow a research topic for the authenticated user."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).toggle_follow_topic(
            user_id=str(user["id"]),
            topic=topic,
            follow=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# ── F3: Research Library, Personal Collections, Private Notes & Shared Library ──


@router.get("/library/collections")
def list_library_collections(request: Request) -> list[dict[str, Any]]:
    """List personal collections belonging strictly to the authenticated user."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_commons_repo(request).list_user_collections(str(user["id"]))


@router.post("/library/collections")
def create_library_collection(request: Request, body: CollectionCreateRequest) -> dict[str, Any]:
    """Create a private research collection for the authenticated user."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).create_collection(
            user_id=str(user["id"]),
            name=body.name,
            description=body.description,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/library/collections/{collection_id}")
def update_library_collection(
    request: Request,
    collection_id: int,
    body: CollectionUpdateRequest,
) -> dict[str, Any]:
    """Rename or update a personal collection belonging to the authenticated user."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).rename_collection(
            user_id=str(user["id"]),
            collection_id=collection_id,
            name=body.name,
            description=body.description,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.delete("/library/collections/{collection_id}")
def delete_library_collection(request: Request, collection_id: int) -> dict[str, Any]:
    """Delete a personal collection owned by the authenticated user."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        ok = get_commons_repo(request).delete_collection(user_id=str(user["id"]), collection_id=collection_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=404, detail=f"Collection #{collection_id} not found.")
    return {"status": "deleted", "collection_id": collection_id}


@router.get("/library/saved")
def list_saved_library_items(
    request: Request,
    collection_id: int | None = Query(default=None, ge=1),
    q: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=250),
    offset: int = Query(default=0, ge=0),
) -> list[dict[str, Any]]:
    """List saved research items and private notes belonging strictly to the authenticated user."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    return get_commons_repo(request).list_user_saved_items(
        user_id=str(user["id"]),
        collection_id=collection_id,
        query=q,
        limit=limit,
        offset=offset,
    )


@router.post("/library/saved")
def save_library_item(request: Request, body: SaveLibraryItemRequest) -> dict[str, Any]:
    """Save a paper, article, external URL, DOI record, or arXiv paper and contribute to shared university catalog."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).save_library_item(
            user_id=str(user["id"]),
            item_type=body.item_type,
            paper_id=body.paper_id,
            title=body.title,
            authors=body.authors,
            abstract=body.abstract,
            source=body.source,
            source_url=body.source_url,
            doi=body.doi,
            arxiv_id=body.arxiv_id,
            openalex_id=body.openalex_id,
            department=body.department,
            published_year=body.published_year,
            collection_ids=body.collection_ids,
            private_notes=body.private_notes,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/library/saved/{saved_item_id}")
def update_saved_library_item(
    request: Request,
    saved_item_id: int,
    body: UpdateSavedItemRequest,
) -> dict[str, Any]:
    """Update private notes or collection assignments for an owned saved library item."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).update_saved_item_notes(
            user_id=str(user["id"]),
            saved_item_id=saved_item_id,
            private_notes=body.private_notes,
            collection_ids=body.collection_ids,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.delete("/library/saved/{saved_item_id}")
def remove_saved_library_item(request: Request, saved_item_id: int) -> dict[str, Any]:
    """Remove an item from the authenticated user's personal saved library."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        ok = get_commons_repo(request).delete_saved_item(user_id=str(user["id"]), saved_item_id=saved_item_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=404, detail=f"Saved item #{saved_item_id} not found.")
    return {"status": "deleted", "saved_item_id": saved_item_id}


@router.post("/library/collections/{collection_id}/items/{saved_item_id}")
def add_item_to_collection(request: Request, collection_id: int, saved_item_id: int) -> dict[str, Any]:
    """Assign an owned saved item to an owned collection."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).add_saved_item_to_collection(
            user_id=str(user["id"]),
            collection_id=collection_id,
            saved_item_id=saved_item_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.delete("/library/collections/{collection_id}/items/{saved_item_id}")
def remove_item_from_collection(request: Request, collection_id: int, saved_item_id: int) -> dict[str, Any]:
    """Remove an item from an owned collection."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).remove_saved_item_from_collection(
            user_id=str(user["id"]),
            collection_id=collection_id,
            saved_item_id=saved_item_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/library/shared")
def list_shared_university_library(
    request: Request,
    q: str | None = Query(default=None),
    item_type: str | None = Query(default=None),
    department: str | None = Query(default=None),
    limit: int = Query(default=80, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[dict[str, Any]]:
    """List university-wide library catalog with save counts, bibliographic metadata, and permitted collections."""
    _, user = resolve_user(request, required=False)
    uid = str(user["id"]) if user else None
    return get_commons_repo(request).list_shared_library_items(
        user_id=uid,
        query=q,
        item_type=item_type,
        department=department,
        limit=limit,
        offset=offset,
    )


@router.get("/library/rss")
def list_curated_rss_articles(
    request: Request,
    q: str | None = Query(default=None),
    department: str | None = Query(default=None),
    limit: int = Query(default=40, ge=1, le=120),
) -> list[dict[str, Any]]:
    """Return curated research news & blog articles ingested from RSS/Atom feeds."""
    resolve_user(request, required=False)
    return get_commons_repo(request).list_rss_articles(query=q, department=department, limit=limit)
