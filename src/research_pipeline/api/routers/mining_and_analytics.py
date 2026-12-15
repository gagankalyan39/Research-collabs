"""FastAPI routes for F5 Unified Search, Dedup & Entities, F6 Co-save & Paper Recs, F7 Trends & Admin Alerts, and F9 Analytics."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from pydantic import BaseModel, Field
from typing import Literal

from research_pipeline.analytics import InstitutionalAnalyticsService
from research_pipeline.analytics.admin_intelligence import (
    get_collaboration_network,
    get_department_analytics,
    get_evaluation_reports,
    get_member_permitted_profile,
    get_paper_analytics,
    get_paper_detail_admin,
    get_pipeline_health,
    get_trend_intelligence,
    list_admin_audit_logs,
    log_admin_action,
    save_evaluation_run,
)
from research_pipeline.api.deps import resolve_admin_user, resolve_user
from research_pipeline.api.schemas import AlertReviewRequest
from research_pipeline.mining import (
    UnifiedSearchService,
    build_and_store_dedup_and_entities,
    compute_and_store_pagerank,
    get_also_saved_papers,
    list_monitoring_alerts,
    recommend_papers_for_user,
    refresh_trends_and_monitoring,
    review_monitoring_alert,
)

router = APIRouter(tags=["search-mining-analytics"])


# ── F5: Unified Federated Search ──────────────────────────────────────────────


@router.get("/search/unified")
def unified_search(
    request: Request,
    q: str = Query(default="", max_length=300),
    mode: str = Query(default="hybrid"),
    department: str | None = Query(default=None),
    source: str | None = Query(default=None),
    content_type: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    limit: int = Query(default=12, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    record_history: bool = Query(default=True),
) -> dict[str, Any]:
    """Search External Scholarly Literature, Chanakya Library, Researchers, and Discussions in one query."""
    _, user = resolve_user(request, required=False)
    uid = str(user["id"]) if user else None
    ingest_pipe = request.app.state.ingest_pipeline
    service = UnifiedSearchService(ingest_pipe.store, ingest_pipe.embedder, settings=request.app.state.settings)
    return service.search(
        query=q,
        user_id=uid,
        mode=mode,
        department=department,
        source=source,
        content_type=content_type,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
        record_history=record_history,
    )


@router.get("/search/history")
def get_search_history(
    request: Request,
    limit: int = Query(default=12, ge=1, le=50),
) -> list[dict[str, Any]]:
    """Return authenticated user's recent unified search queries."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    ingest_pipe = request.app.state.ingest_pipeline
    service = UnifiedSearchService(ingest_pipe.store, ingest_pipe.embedder)
    return service.get_search_history(str(user["id"]), limit=limit)


@router.post("/dedup/run")
def run_dedup_and_graph(request: Request) -> dict[str, Any]:
    """Run MinHash+LSH deduplication, author entity resolution, and citation PageRank (admin required)."""
    _, admin_user = resolve_admin_user(request)
    store = request.app.state.ingest_pipeline.store
    dedup_stats = build_and_store_dedup_and_entities(store)
    graph_stats = compute_and_store_pagerank(store)
    log_admin_action(
        store,
        admin_user_id=str(admin_user["id"]),
        admin_email=str(admin_user["email"]),
        action_type="dedup_run",
        target_type="pipeline",
        target_id="dedup_and_pagerank",
        details={"dedup_clusters": dedup_stats.get("clusters_saved"), "pagerank_nodes": graph_stats.get("nodes_scored")},
    )
    return {"dedup_and_entities": dedup_stats, "citation_graph": graph_stats}


@router.get("/entities/authors")
def list_resolved_authors(
    request: Request,
    q: str | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=150),
) -> list[dict[str, Any]]:
    """List normalized & disambiguated author entities with variant names."""
    store = request.app.state.ingest_pipeline.store
    where = "WHERE 1=1"
    params: list[Any] = []
    if q and q.strip():
        like_q = f"%{q.strip().lower()}%"
        where = "WHERE LOWER(canonical_name) LIKE %s OR LOWER(variant_names::text) LIKE %s"
        params.extend([like_q, like_q])
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT entity_id, canonical_name, normalized_key, variant_names,
                       departments, paper_ids, mention_count
                FROM author_entities
                {where}
                ORDER BY mention_count DESC, canonical_name ASC
                LIMIT %s
                """,
                (*params, limit),
            )
            return [dict(r) for r in cur.fetchall()]


# ── F6: Recommendations & Co-save Collaborative Filtering ───────────────────────


@router.get("/recommendations/papers")
def recommended_papers(
    request: Request,
    limit: int = Query(default=12, ge=1, le=40),
) -> dict[str, Any]:
    """Return personalized & collaborative-filtering paper recommendations with cold-start handling."""
    _, user = resolve_user(request, required=False)
    uid = str(user["id"]) if user else None
    store = request.app.state.ingest_pipeline.store
    return recommend_papers_for_user(store, user_id=uid, limit=limit)


@router.get("/recommendations/cosaves/{paper_id}")
def cosave_recommendations(
    request: Request,
    paper_id: int,
    limit: int = Query(default=6, ge=1, le=20),
) -> dict[str, Any]:
    """Return 'Members who saved this also saved' items backed by FP-Growth + Item-CF."""
    _, user = resolve_user(request, required=False)
    uid = str(user["id"]) if user else None
    store = request.app.state.ingest_pipeline.store
    if not store.user_can_access_document(paper_id, uid):
        raise HTTPException(status_code=403, detail="You do not have permission to access this paper.")
    items = get_also_saved_papers(store, paper_id, user_id=uid, limit=limit)
    return {"paper_id": paper_id, "items": items}


# ── F7: Trends & Spike Detection + Admin Monitoring Alerts ────────────────────


@router.get("/trends")
def get_trends(
    request: Request,
    window_days: int = Query(default=7, ge=1, le=90),
    department: str | None = Query(default=None),
) -> dict[str, Any]:
    """Compute sliding-window research topic trends (daily/weekly/monthly) & burst detection."""
    _, user = resolve_user(request, required=False)
    store = request.app.state.ingest_pipeline.store
    clean_dept = department.strip().upper() if department and department.strip() else None
    return refresh_trends_and_monitoring(store, window_days=window_days, department=clean_dept)


@router.post("/admin/monitoring/scan")
def run_monitoring_scan(
    request: Request,
    window_days: int = Query(default=7, ge=1, le=90),
) -> dict[str, Any]:
    """Re-run sliding-window spike detection & explainable spam/anomaly scan (admin only)."""
    _, admin_user = resolve_admin_user(request)
    store = request.app.state.ingest_pipeline.store
    res = refresh_trends_and_monitoring(store, window_days=window_days)
    alerts = list_monitoring_alerts(store, limit=120)
    log_admin_action(
        store,
        admin_user_id=str(admin_user["id"]),
        admin_email=str(admin_user["email"]),
        action_type="monitoring_scan",
        target_type="system",
        target_id="monitoring_alerts",
        details={"window_days": window_days, "alerts_count": len(alerts)},
    )
    return {"trends": res, "alerts_count": len(alerts), "alerts": alerts}


@router.get("/admin/monitoring/alerts")
def get_monitoring_alerts(
    request: Request,
    status: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    alert_type: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
) -> list[dict[str, Any]]:
    """List flagged spam accounts, abusive posts, voting bursts, PDF failures & topic spike alerts for admin review."""
    resolve_admin_user(request)
    store = request.app.state.ingest_pipeline.store
    return list_monitoring_alerts(store, status=status, severity=severity, alert_type=alert_type, limit=limit)


@router.post("/admin/monitoring/alerts/{alert_id}/review")
def review_alert(
    request: Request,
    alert_id: int,
    body: AlertReviewRequest,
) -> dict[str, Any]:
    """Record admin human-in-the-loop disposition and moderation notes on an alert."""
    _, admin_user = resolve_admin_user(request)
    store = request.app.state.ingest_pipeline.store
    notes = (body.moderation_notes or body.note or "").strip() or None
    updated = review_monitoring_alert(
        store,
        alert_id,
        reviewer_user_id=str(admin_user["id"]),
        status=body.status,
        moderation_notes=notes,
    )
    if not updated:
        raise HTTPException(status_code=404, detail=f"Monitoring alert #{alert_id} not found.")
    log_admin_action(
        store,
        admin_user_id=str(admin_user["id"]),
        admin_email=str(admin_user["email"]),
        action_type="alert_reviewed",
        target_type="alert",
        target_id=str(alert_id),
        details={"status": body.status, "moderation_notes": notes, "alert_type": updated.get("alert_type")},
    )
    return updated


# ── F9: Institutional Analytics Dashboard & Sub-Pages (Admin Only) ─────────────


@router.get("/analytics/dashboard")
def get_analytics_dashboard(
    request: Request,
    department: str | None = Query(default=None),
    topic: str | None = Query(default=None),
    member_id: int | None = Query(default=None, ge=1),
    date_range: str = Query(default="all"),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
) -> dict[str, Any]:
    """University-wide KPIs, department breakdown, DuckDB Parquet metrics & hierarchical drill-down (admin only)."""
    resolve_admin_user(request)
    cfg = request.app.state.settings
    store = request.app.state.ingest_pipeline.store
    svc = InstitutionalAnalyticsService(store, cfg.data_dir / "commons")
    return svc.get_dashboard(
        department=department,
        topic=topic,
        member_id=member_id,
        date_range=date_range,
        date_from=date_from,
        date_to=date_to,
    )


@router.get("/analytics/drilldown")
def get_analytics_drilldown(
    request: Request,
    department: str | None = Query(default=None),
    topic: str | None = Query(default=None),
    member_id: int | None = Query(default=None, ge=1),
    date_range: str = Query(default="all"),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
) -> dict[str, Any]:
    """Hierarchical University -> Department -> Topic -> Member drill-down (admin only)."""
    resolve_admin_user(request)
    cfg = request.app.state.settings
    store = request.app.state.ingest_pipeline.store
    svc = InstitutionalAnalyticsService(store, cfg.data_dir / "commons")
    return svc.drilldown(
        department=department,
        topic=topic,
        member_id=member_id,
        date_range=date_range,
        date_from=date_from,
        date_to=date_to,
    )


@router.get("/analytics/departments")
def get_admin_department_analytics(
    request: Request,
    department: str | None = Query(default=None),
    topic: str | None = Query(default=None),
    date_range: str = Query(default="all"),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
) -> dict[str, Any]:
    """Dedicated department comparison, interests, time-series & cross-department interactions (admin only)."""
    resolve_admin_user(request)
    store = request.app.state.ingest_pipeline.store
    return get_department_analytics(
        store,
        department=department,
        topic=topic,
        date_range=date_range,
        date_from=date_from,
        date_to=date_to,
    )


@router.get("/analytics/trends")
def get_admin_trends_intelligence(
    request: Request,
    window_days: int = Query(default=7, ge=1, le=90),
    department: str | None = Query(default=None),
    date_range: str = Query(default="all"),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
) -> dict[str, Any]:
    """Admin trend intelligence: Top 10/20, emerging vs popular, daily/weekly/monthly, dept mix (admin only)."""
    resolve_admin_user(request)
    store = request.app.state.ingest_pipeline.store
    return get_trend_intelligence(
        store,
        window_days=window_days,
        department=department,
        date_range=date_range,
        date_from=date_from,
        date_to=date_to,
    )


@router.get("/analytics/network")
def get_admin_collaboration_network(
    request: Request,
    department: str | None = Query(default=None),
    topic: str | None = Query(default=None),
    collaboration_type: str = Query(default="all"),
    date_range: str = Query(default="all"),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
) -> dict[str, Any]:
    """Interactive collaboration & social network distinguishing true research ties from social follows (admin only)."""
    resolve_admin_user(request)
    store = request.app.state.ingest_pipeline.store
    return get_collaboration_network(
        store,
        department=department,
        topic=topic,
        collaboration_type=collaboration_type,
        date_range=date_range,
        date_from=date_from,
        date_to=date_to,
    )


@router.get("/analytics/papers")
def get_admin_paper_analytics(
    request: Request,
    department: str | None = Query(default=None),
    topic: str | None = Query(default=None),
    source: str | None = Query(default=None),
    year: int | None = Query(default=None, ge=1900, le=2100),
    sort_by: str = Query(default="saves"),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=40, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Sortable, filterable research paper analytics combining PostgreSQL + DuckDB Parquet (admin only)."""
    resolve_admin_user(request)
    cfg = request.app.state.settings
    store = request.app.state.ingest_pipeline.store
    return get_paper_analytics(
        store,
        cfg.data_dir / "commons",
        department=department,
        topic=topic,
        source=source,
        year=year,
        sort_by=sort_by,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.get("/analytics/papers/{paper_id}")
def get_admin_paper_detail(paper_id: int, request: Request) -> dict[str, Any]:
    """Inspect bibliographic metadata and impact statistics for a specific paper (admin only)."""
    resolve_admin_user(request)
    store = request.app.state.ingest_pipeline.store
    detail = get_paper_detail_admin(store, paper_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Paper #{paper_id} not found.")
    return detail


@router.get("/admin/pipeline-health")
def get_admin_pipeline_health(request: Request) -> dict[str, Any]:
    """Technical ingestion, OCR, embedding, pgvector, DuckDB & connector status (admin only)."""
    resolve_admin_user(request)
    cfg = request.app.state.settings
    store = request.app.state.ingest_pipeline.store
    return get_pipeline_health(store, cfg)


@router.get("/admin/audit-logs")
def get_admin_audit_logs(
    request: Request,
    action_type: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=250),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List recorded administrative audit trail entries (admin only)."""
    resolve_admin_user(request)
    store = request.app.state.ingest_pipeline.store
    return list_admin_audit_logs(store, action_type=action_type, limit=limit, offset=offset)


@router.get("/admin/users/{user_id}/profile")
def get_admin_member_profile(user_id: str, request: Request) -> dict[str, Any]:
    """Inspect permitted researcher profile, activity summary, and moderation history (admin only)."""
    resolve_admin_user(request)
    store = request.app.state.ingest_pipeline.store
    data = get_member_permitted_profile(store, user_id)
    if not data:
        raise HTTPException(status_code=404, detail="User account not found.")
    return data


@router.get("/evaluation/reports")
def get_stored_evaluation_reports(request: Request) -> dict[str, Any]:
    """Return latest saved benchmark evaluation and historical runs without forcing re-execution (admin only)."""
    resolve_admin_user(request)
    cfg = request.app.state.settings
    store = request.app.state.ingest_pipeline.store
    return get_evaluation_reports(store, cfg.data_dir / "commons")


@router.get("/evaluation/run")
@router.post("/evaluation/run")
def run_evaluation_suite(request: Request) -> dict[str, Any]:
    """Execute reproducible quantitative evaluation suite across Search, Dedup, Recs, Trends, Spam & RAG (admin only)."""
    _, admin_user = resolve_admin_user(request)
    from research_pipeline.evaluation.benchmark import run_all_evaluations

    cfg = request.app.state.settings
    ingest_pipe = request.app.state.ingest_pipeline
    qa_pipe = request.app.state.qa_pipeline
    results = run_all_evaluations(cfg, store=ingest_pipe.store, embedder=ingest_pipe.embedder, qa_pipe=qa_pipe)
    save_evaluation_run(ingest_pipe.store, run_by_user_id=str(admin_user["id"]), results=results)
    log_admin_action(
        ingest_pipe.store,
        admin_user_id=str(admin_user["id"]),
        admin_email=str(admin_user["email"]),
        action_type="evaluation_run",
        target_type="system",
        target_id="evaluation_suite",
        details={"evaluated_at": results.get("evaluated_at")},
    )
    return results


class AdminRoleUpdateRequest(BaseModel):
    role: Literal["student", "researcher", "faculty", "admin"]


@router.post("/admin/users/{user_id}/role")
def admin_update_user_role(user_id: str, body: AdminRoleUpdateRequest, request: Request) -> dict[str, Any]:
    """Update a university member's institutional role (admin only, guards last admin)."""
    _, admin_user = resolve_admin_user(request)
    store = request.app.state.ingest_pipeline.store
    prev_role = None
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT user_id, role, email FROM user_profiles WHERE user_id = %s", (user_id,))
            target = cur.fetchone()
            if not target:
                raise HTTPException(status_code=404, detail="User account not found.")
            prev_role = target["role"]
            if admin_user["id"] == user_id and body.role != "admin":
                cur.execute("SELECT COUNT(*) AS cnt FROM user_profiles WHERE role = 'admin'")
                row = cur.fetchone()
                admin_count = int((row or {}).get("cnt") or 0)
                if admin_count <= 1:
                    raise HTTPException(status_code=400, detail="Cannot demote the last remaining Super Admin account.")
            cur.execute(
                "UPDATE user_profiles SET role = %s, updated_at = NOW() WHERE user_id = %s",
                (body.role, user_id),
            )
            cur.execute(
                "UPDATE university_members SET role = %s WHERE user_id = %s",
                (body.role, user_id),
            )
        conn.commit()
    log_admin_action(
        store,
        admin_user_id=str(admin_user["id"]),
        admin_email=str(admin_user["email"]),
        action_type="role_updated",
        target_type="user",
        target_id=user_id,
        details={"email": target.get("email"), "from_role": prev_role, "to_role": body.role},
    )
    return {"user_id": user_id, "role": body.role, "updated": True}


class AdminBlockUserRequest(BaseModel):
    blocked: bool
    reason: str | None = Field(default=None, max_length=300)


@router.post("/admin/users/{user_id}/block")
def admin_block_user(user_id: str, body: AdminBlockUserRequest, request: Request) -> dict[str, Any]:
    """Suspend or reinstate a user account and revoke all active sessions when blocked (admin only)."""
    _, admin_user = resolve_admin_user(request)
    store = request.app.state.ingest_pipeline.store
    clean_reason = (body.reason or "").strip() or None
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT user_id, email, role, COALESCE(is_blocked, FALSE) AS is_blocked FROM user_profiles WHERE user_id = %s",
                (user_id,),
            )
            target = cur.fetchone()
            if not target:
                raise HTTPException(status_code=404, detail="User account not found.")
            if body.blocked and admin_user["id"] == user_id:
                raise HTTPException(status_code=400, detail="Cannot block your own Super Admin account.")
            if body.blocked and str(target["role"]).lower() == "admin":
                cur.execute(
                    "SELECT COUNT(*) AS cnt FROM user_profiles WHERE role = 'admin' AND COALESCE(is_blocked, FALSE) = FALSE"
                )
                admin_count = int((cur.fetchone() or {}).get("cnt") or 0)
                if admin_count <= 1 and not bool(target["is_blocked"]):
                    raise HTTPException(status_code=400, detail="Cannot block the last remaining active Super Admin account.")

            revoked = 0
            if body.blocked:
                cur.execute(
                    """
                    UPDATE user_profiles
                    SET is_blocked = TRUE,
                        blocked_reason = %s,
                        blocked_at = NOW(),
                        blocked_by_user_id = %s,
                        updated_at = NOW()
                    WHERE user_id = %s
                    """,
                    (clean_reason, admin_user["id"], user_id),
                )
                cur.execute("DELETE FROM user_sessions WHERE user_id = %s", (user_id,))
                revoked = cur.rowcount or 0
                cur.execute(
                    "UPDATE university_members SET spam_review_status = 'flagged' WHERE user_id = %s",
                    (user_id,),
                )
            else:
                cur.execute(
                    """
                    UPDATE user_profiles
                    SET is_blocked = FALSE,
                        blocked_reason = NULL,
                        blocked_at = NULL,
                        blocked_by_user_id = NULL,
                        updated_at = NOW()
                    WHERE user_id = %s
                    """,
                    (user_id,),
                )
                cur.execute(
                    "UPDATE university_members SET spam_review_status = 'clear' WHERE user_id = %s",
                    (user_id,),
                )
        conn.commit()
    log_admin_action(
        store,
        admin_user_id=str(admin_user["id"]),
        admin_email=str(admin_user["email"]),
        action_type="user_blocked" if body.blocked else "user_unblocked",
        target_type="user",
        target_id=user_id,
        details={"email": target.get("email"), "reason": clean_reason, "revoked_sessions": revoked},
    )
    return {
        "user_id": user_id,
        "is_blocked": body.blocked,
        "blocked_reason": clean_reason if body.blocked else None,
        "revoked_sessions": revoked,
    }


@router.post("/admin/users/{user_id}/revoke-sessions")
def admin_revoke_user_sessions(user_id: str, request: Request) -> dict[str, Any]:
    """Sign out a user from all active sessions without blocking their account (admin only)."""
    _, admin_user = resolve_admin_user(request)
    if admin_user["id"] == user_id:
        raise HTTPException(status_code=400, detail="Use Sign out to end your own active session.")
    store = request.app.state.ingest_pipeline.store
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT user_id, email FROM user_profiles WHERE user_id = %s", (user_id,))
            target = cur.fetchone()
            if not target:
                raise HTTPException(status_code=404, detail="User account not found.")
            cur.execute("DELETE FROM user_sessions WHERE user_id = %s", (user_id,))
            revoked = cur.rowcount or 0
        conn.commit()
    log_admin_action(
        store,
        admin_user_id=str(admin_user["id"]),
        admin_email=str(admin_user["email"]),
        action_type="sessions_revoked",
        target_type="user",
        target_id=user_id,
        details={"email": target.get("email"), "revoked_sessions": revoked},
    )
    return {"user_id": user_id, "revoked_sessions": revoked}
