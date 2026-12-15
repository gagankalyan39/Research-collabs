"""Institutional Admin Intelligence Services: overview filters, departments, trends, network, papers, members, pipeline health, audit log & eval history."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any

import duckdb
from psycopg.types.json import Jsonb

from research_pipeline.mining.trends_and_monitoring import refresh_trends_and_monitoring

_FILTER_RANGE_DAYS = {
    "7d": 7,
    "30d": 30,
    "90d": 90,
    "6m": 180,
    "12m": 365,
}


def resolve_filter_window(
    *,
    date_range: str | None = "all",
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    """Normalize admin global date filters into UTC datetimes and human labels."""
    clean_range = (date_range or "all").strip().lower()
    now = datetime.now(timezone.utc)
    start_dt: datetime | None = None
    end_dt: datetime | None = None

    def _parse_iso(raw: str | None, end_of_day: bool = False) -> datetime | None:
        if not raw or not raw.strip():
            return None
        val = raw.strip()
        if len(val) == 10:
            suffix = "T23:59:59+00:00" if end_of_day else "T00:00:00+00:00"
            val = val + suffix
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    if clean_range == "custom" or (date_from and date_from.strip()) or (date_to and date_to.strip()):
        try:
            start_dt = _parse_iso(date_from, end_of_day=False)
            end_dt = _parse_iso(date_to, end_of_day=True)
            clean_range = "custom"
        except ValueError:
            clean_range = "all"
            start_dt = end_dt = None
    elif clean_range in _FILTER_RANGE_DAYS:
        days = _FILTER_RANGE_DAYS[clean_range]
        start_dt = now - timedelta(days=days)
        end_dt = now

    return {
        "date_range": clean_range,
        "start_dt": start_dt,
        "end_dt": end_dt,
        "date_from": start_dt.date().isoformat() if start_dt else None,
        "date_to": end_dt.date().isoformat() if end_dt else None,
    }


def _iso_fields(rows: list[Any], keys: tuple[str, ...] = ("created_at", "updated_at", "blocked_at", "reviewed_at", "joined_at", "evaluated_at")) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        for k in keys:
            if hasattr(item.get(k), "isoformat"):
                item[k] = item[k].isoformat()
        out.append(item)
    return out


def log_admin_action(
    store: Any,
    *,
    admin_user_id: str | None,
    admin_email: str,
    action_type: str,
    target_type: str,
    target_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Persist sensitive administrative actions in `admin_audit_logs` cleanly."""
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO admin_audit_logs (admin_user_id, admin_email, action_type, target_type, target_id, details)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    admin_user_id,
                    admin_email,
                    action_type,
                    target_type,
                    target_id,
                    Jsonb(details or {}),
                ),
            )
        conn.commit()


def list_admin_audit_logs(
    store: Any,
    *,
    action_type: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    """Return paginated audit log records without exposing secrets or private content."""
    clean_action = action_type.strip() if action_type and action_type.strip() else None
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*) AS total
                FROM admin_audit_logs
                WHERE (CAST(%s AS TEXT) IS NULL OR action_type = CAST(%s AS TEXT))
                """,
                (clean_action, clean_action),
            )
            total = int((cur.fetchone() or {}).get("total") or 0)
            cur.execute(
                """
                SELECT a.id, a.admin_user_id, a.admin_email,
                       COALESCE(up.full_name, a.admin_email) AS admin_name,
                       a.action_type, a.target_type, a.target_id, a.details, a.created_at
                FROM admin_audit_logs a
                LEFT JOIN user_profiles up ON up.user_id = a.admin_user_id
                WHERE (CAST(%s AS TEXT) IS NULL OR a.action_type = CAST(%s AS TEXT))
                ORDER BY a.created_at DESC, a.id DESC
                LIMIT %s OFFSET %s
                """,
                (clean_action, clean_action, limit, offset),
            )
            items = _iso_fields(cur.fetchall(), ("created_at",))
    return {"total": total, "items": items}


def get_department_analytics(
    store: Any,
    *,
    department: str | None = None,
    topic: str | None = None,
    date_range: str | None = "all",
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    """Department comparison, topic distribution, activity trends, and cross-department collaborations."""
    win = resolve_filter_window(date_range=date_range, date_from=date_from, date_to=date_to)
    start_dt, end_dt = win["start_dt"], win["end_dt"]
    clean_dept = department.strip().upper() if department and department.strip() else None
    clean_topic = topic.strip().lower() if topic and topic.strip() else None

    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    m.department,
                    COUNT(DISTINCT m.id)::INT AS researchers,
                    COUNT(DISTINCT m.id) FILTER (WHERE LOWER(m.role) = 'student')::INT AS students,
                    COUNT(DISTINCT m.id) FILTER (WHERE LOWER(m.role) IN ('faculty', 'researcher'))::INT AS faculty_and_researchers,
                    (
                        SELECT COUNT(DISTINCT dp.paper_id)
                        FROM dim_paper dp
                        WHERE UPPER(COALESCE(dp.department_tag, '')) = UPPER(m.department)
                          AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR dp.created_at >= CAST(%s AS TIMESTAMPTZ))
                          AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR dp.created_at <= CAST(%s AS TIMESTAMPTZ))
                    )::INT AS papers,
                    (
                        SELECT COUNT(*)
                        FROM university_posts p
                        WHERE UPPER(p.department) = UPPER(m.department) AND p.is_deleted = FALSE
                          AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR p.created_at >= CAST(%s AS TIMESTAMPTZ))
                          AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR p.created_at <= CAST(%s AS TIMESTAMPTZ))
                    )::INT AS posts,
                    (
                        SELECT COUNT(*)
                        FROM university_comments uc
                        INNER JOIN university_members cm ON cm.id = uc.author_id
                        WHERE UPPER(cm.department) = UPPER(m.department)
                          AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR uc.created_at >= CAST(%s AS TIMESTAMPTZ))
                          AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR uc.created_at <= CAST(%s AS TIMESTAMPTZ))
                    )::INT AS comments,
                    (
                        SELECT COUNT(*)
                        FROM library_saves ls
                        INNER JOIN university_members lm ON lm.id = ls.member_id
                        WHERE UPPER(lm.department) = UPPER(m.department)
                          AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ls.created_at >= CAST(%s AS TIMESTAMPTZ))
                          AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ls.created_at <= CAST(%s AS TIMESTAMPTZ))
                    )::INT AS saves,
                    (
                        SELECT COUNT(*)
                        FROM activity_events ae
                        INNER JOIN university_members am ON am.id = ae.member_id
                        WHERE UPPER(am.department) = UPPER(m.department)
                          AND (CAST(%s AS TEXT) IS NULL OR LOWER(COALESCE(ae.topic, '')) = CAST(%s AS TEXT))
                          AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at >= CAST(%s AS TIMESTAMPTZ))
                          AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at <= CAST(%s AS TIMESTAMPTZ))
                    )::INT AS activity_events
                FROM university_members m
                WHERE LOWER(m.email) NOT LIKE 'promo.acct%%'
                  AND (CAST(%s AS TEXT) IS NULL OR UPPER(m.department) = CAST(%s AS TEXT))
                GROUP BY m.department
                ORDER BY activity_events DESC, posts DESC, researchers DESC
                """,
                (
                    start_dt, start_dt, end_dt, end_dt,
                    start_dt, start_dt, end_dt, end_dt,
                    start_dt, start_dt, end_dt, end_dt,
                    start_dt, start_dt, end_dt, end_dt,
                    clean_topic, clean_topic, start_dt, start_dt, end_dt, end_dt,
                    clean_dept, clean_dept,
                ),
            )
            departments = [dict(r) for r in cur.fetchall()]
            for d in departments:
                res_cnt = max(1, int(d.get("researchers") or 0))
                eng = int(d.get("posts") or 0) * 3 + int(d.get("comments") or 0) * 2 + int(d.get("saves") or 0) * 2 + int(d.get("activity_events") or 0)
                d["engagement_score"] = round(eng / res_cnt, 1)

            # Interests distribution per department
            cur.execute(
                """
                SELECT UPPER(m.department) AS department, m.interests
                FROM university_members m
                WHERE LOWER(m.email) NOT LIKE 'promo.acct%%'
                  AND (CAST(%s AS TEXT) IS NULL OR UPPER(m.department) = CAST(%s AS TEXT))
                """,
                (clean_dept, clean_dept),
            )
            dept_interest_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
            overall_interests: dict[str, int] = defaultdict(int)
            for r in cur.fetchall():
                dcode = str(r["department"])
                for item in r.get("interests") or []:
                    lbl = str(item).strip()
                    if lbl:
                        dept_interest_counts[dcode][lbl] += 1
                        overall_interests[lbl] += 1

            interests_by_department = [
                {
                    "department": dcode,
                    "top_interests": [
                        {"interest": k, "count": v}
                        for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
                    ],
                }
                for dcode, counts in sorted(dept_interest_counts.items())
            ]

            # Monthly activity trends across top departments (or filtered department)
            cur.execute(
                """
                SELECT
                    TO_CHAR(DATE_TRUNC('month', ae.created_at), 'YYYY-MM') AS month,
                    UPPER(m.department) AS department,
                    COUNT(*)::INT AS events,
                    COUNT(*) FILTER (WHERE ae.event_type = 'save')::INT AS saves,
                    COUNT(*) FILTER (WHERE ae.event_type = 'search')::INT AS searches
                FROM activity_events ae
                INNER JOIN university_members m ON m.id = ae.member_id
                WHERE LOWER(m.email) NOT LIKE 'promo.acct%%'
                  AND (CAST(%s AS TEXT) IS NULL OR UPPER(m.department) = CAST(%s AS TEXT))
                  AND (CAST(%s AS TEXT) IS NULL OR LOWER(COALESCE(ae.topic, '')) = CAST(%s AS TEXT))
                  AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at >= CAST(%s AS TIMESTAMPTZ))
                  AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ae.created_at <= CAST(%s AS TIMESTAMPTZ))
                GROUP BY 1, 2
                ORDER BY 1 ASC, 2 ASC
                """,
                (clean_dept, clean_dept, clean_topic, clean_topic, start_dt, start_dt, end_dt, end_dt),
            )
            trend_rows = [dict(r) for r in cur.fetchall()]

            # Cross-department research discussions & follows interaction matrix
            cur.execute(
                """
                SELECT
                    UPPER(cm.department) AS from_dept,
                    UPPER(am.department) AS to_dept,
                    COUNT(*)::INT AS weight
                FROM university_comments c
                INNER JOIN university_members cm ON cm.id = c.author_id
                INNER JOIN university_posts p ON p.id = c.post_id AND p.is_deleted = FALSE
                INNER JOIN university_members am ON am.id = p.author_id
                WHERE UPPER(cm.department) <> UPPER(am.department)
                  AND LOWER(cm.email) NOT LIKE 'promo.acct%%'
                  AND LOWER(am.email) NOT LIKE 'promo.acct%%'
                  AND (CAST(%s AS TEXT) IS NULL OR UPPER(cm.department) = CAST(%s AS TEXT) OR UPPER(am.department) = CAST(%s AS TEXT))
                  AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR c.created_at >= CAST(%s AS TIMESTAMPTZ))
                  AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR c.created_at <= CAST(%s AS TIMESTAMPTZ))
                GROUP BY 1, 2
                ORDER BY weight DESC
                """,
                (clean_dept, clean_dept, clean_dept, start_dt, start_dt, end_dt, end_dt),
            )
            cross_interactions = [dict(r) for r in cur.fetchall()]

            # Selected department top researchers
            selected_researchers: list[dict[str, Any]] = []
            if clean_dept:
                cur.execute(
                    """
                    SELECT
                        m.id, m.name, m.role, m.department, m.interests,
                        COUNT(DISTINCT ls.id)::INT AS saves,
                        COUNT(DISTINCT up.id)::INT AS posts,
                        COUNT(DISTINCT ae.id)::INT AS events
                    FROM university_members m
                    LEFT JOIN library_saves ls ON ls.member_id = m.id
                    LEFT JOIN university_posts up ON up.author_id = m.id AND up.is_deleted = FALSE
                    LEFT JOIN activity_events ae ON ae.member_id = m.id
                    WHERE UPPER(m.department) = CAST(%s AS TEXT)
                      AND LOWER(m.email) NOT LIKE 'promo.acct%%'
                    GROUP BY m.id
                    ORDER BY events DESC, posts DESC, saves DESC
                    LIMIT 15
                    """,
                    (clean_dept,),
                )
                selected_researchers = [dict(r) for r in cur.fetchall()]

    return {
        "filters": {
            "department": clean_dept,
            "topic": clean_topic,
            "date_range": win["date_range"],
            "date_from": win["date_from"],
            "date_to": win["date_to"],
        },
        "departments": departments,
        "interests_by_department": interests_by_department,
        "overall_interest_distribution": [
            {"topic": k, "count": v}
            for k, v in sorted(overall_interests.items(), key=lambda kv: (-kv[1], kv[0]))[:12]
        ],
        "activity_trends": trend_rows,
        "cross_department_interactions": cross_interactions,
        "selected_department_researchers": selected_researchers,
    }


def get_trend_intelligence(
    store: Any,
    *,
    window_days: int = 7,
    department: str | None = None,
    date_range: str | None = "all",
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    """Detailed daily/weekly/monthly trends, emerging vs consistently popular topics, dept mix & co-occurrences."""
    clean_dept = department.strip().upper() if department and department.strip() else None
    base = refresh_trends_and_monitoring(store, window_days=window_days, department=clean_dept)
    win = resolve_filter_window(date_range=date_range, date_from=date_from, date_to=date_to)
    start_dt, end_dt = win["start_dt"], win["end_dt"]

    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    i1.name AS topic_a,
                    i2.name AS topic_b,
                    COUNT(*)::INT AS shared_posts
                FROM post_interests pi1
                INNER JOIN post_interests pi2 ON pi1.post_id = pi2.post_id AND pi1.interest_id < pi2.interest_id
                INNER JOIN interests i1 ON i1.id = pi1.interest_id
                INNER JOIN interests i2 ON i2.id = pi2.interest_id
                INNER JOIN university_posts up ON up.id = pi1.post_id AND up.is_deleted = FALSE
                WHERE (CAST(%s AS TEXT) IS NULL OR UPPER(up.department) = CAST(%s AS TEXT))
                  AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR up.created_at >= CAST(%s AS TIMESTAMPTZ))
                  AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR up.created_at <= CAST(%s AS TIMESTAMPTZ))
                GROUP BY 1, 2
                ORDER BY shared_posts DESC
                LIMIT 20
                """,
                (clean_dept, clean_dept, start_dt, start_dt, end_dt, end_dt),
            )
            related_topics = [dict(r) for r in cur.fetchall()]

    all_topics = list(base.get("trending_topics") or [])
    emerging_topics = [
        t for t in all_topics if t.get("classification") == "emerging_spike" or t.get("is_spike")
    ]
    steady_popular = [
        t for t in all_topics if t.get("classification") == "consistently_popular"
    ]

    return {
        **base,
        "filters": {
            "department": clean_dept,
            "date_range": win["date_range"],
            "date_from": win["date_from"],
            "date_to": win["date_to"],
        },
        "top_10_topics": all_topics[:10],
        "top_20_topics": all_topics[:20],
        "emerging_topics": emerging_topics,
        "consistently_popular_topics": steady_popular[:12],
        "related_topics": related_topics,
    }


def get_collaboration_network(
    store: Any,
    *,
    department: str | None = None,
    topic: str | None = None,
    collaboration_type: str | None = "all",
    date_range: str | None = "all",
    date_from: str | None = None,
    date_to: str | None = None,
    limit_edges: int = 160,
) -> dict[str, Any]:
    """Build factual institutional network distinguishing true research collaborations from social ties."""
    win = resolve_filter_window(date_range=date_range, date_from=date_from, date_to=date_to)
    start_dt, end_dt = win["start_dt"], win["end_dt"]
    clean_dept = department.strip().upper() if department and department.strip() else None
    clean_topic = topic.strip().lower() if topic and topic.strip() else None
    clean_type = (collaboration_type or "all").strip().lower()

    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, user_id, name, role, department, interests
                FROM university_members
                WHERE LOWER(email) NOT LIKE 'promo.acct%%'
                ORDER BY id ASC
                """
            )
            raw_members = [dict(r) for r in cur.fetchall()]
            member_by_id = {int(m["id"]): m for m in raw_members}
            member_by_uid = {str(m["user_id"]): int(m["id"]) for m in raw_members if m.get("user_id")}
            member_by_name_lower = {str(m["name"]).strip().lower(): int(m["id"]) for m in raw_members if m.get("name")}

            edges: list[dict[str, Any]] = []

            def _add_edge(src: int, dst: int, etype: str, category: str, weight: int = 1, label: str = "") -> None:
                if src == dst or src not in member_by_id or dst not in member_by_id:
                    return
                ms = member_by_id[src]
                md = member_by_id[dst]
                if clean_dept and str(ms["department"]).upper() != clean_dept and str(md["department"]).upper() != clean_dept:
                    return
                if clean_topic:
                    interests_blob = " ".join(str(x).lower() for x in (ms.get("interests") or []) + (md.get("interests") or []))
                    if clean_topic not in interests_blob and clean_topic not in label.lower():
                        return
                edges.append(
                    {
                        "source": src,
                        "target": dst,
                        "source_name": ms["name"],
                        "source_dept": ms["department"],
                        "target_name": md["name"],
                        "target_dept": md["department"],
                        "cross_department": str(ms["department"]).upper() != str(md["department"]).upper(),
                        "collaboration_type": etype,
                        "category": category,
                        "weight": int(weight),
                        "label": label,
                    }
                )

            # 1. Shared publications via recorded paper_ids on author_entities OR matched campus authors on multi-author papers
            if clean_type in ("all", "collaborations_only", "shared_publications"):
                cur.execute(
                    """
                    SELECT p.id, p.title, p.authors, p.created_at
                    FROM papers p
                    WHERE p.visibility = 'public'
                      AND jsonb_array_length(p.authors) >= 2
                      AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR p.created_at >= CAST(%s AS TIMESTAMPTZ))
                      AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR p.created_at <= CAST(%s AS TIMESTAMPTZ))
                    """,
                    (start_dt, start_dt, end_dt, end_dt),
                )
                co_pub_pairs: dict[tuple[int, int], int] = defaultdict(int)
                for p in cur.fetchall():
                    matched_ids: list[int] = []
                    for a in p.get("authors") or []:
                        aname = str(a).strip().lower()
                        if aname in member_by_name_lower:
                            matched_ids.append(member_by_name_lower[aname])
                    matched_ids = sorted(set(matched_ids))
                    for i in range(len(matched_ids)):
                        for j in range(i + 1, len(matched_ids)):
                            co_pub_pairs[(matched_ids[i], matched_ids[j])] += 1
                for (u, v), w in co_pub_pairs.items():
                    _add_edge(u, v, "shared_publications", "collaboration", w, f"{w} co-authored publication(s)")

            # 2. Shared document projects / ACL collaborations (`document_access` beyond owner)
            if clean_type in ("all", "collaborations_only", "shared_documents"):
                cur.execute(
                    """
                    SELECT p.owner_user_id, da.user_id, COUNT(*)::INT AS doc_count
                    FROM document_access da
                    INNER JOIN papers p ON p.id = da.paper_id
                    WHERE da.access_level <> 'owner'
                      AND p.owner_user_id IS NOT NULL
                      AND da.user_id <> p.owner_user_id
                      AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR da.created_at >= CAST(%s AS TIMESTAMPTZ))
                      AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR da.created_at <= CAST(%s AS TIMESTAMPTZ))
                    GROUP BY 1, 2
                    """,
                    (start_dt, start_dt, end_dt, end_dt),
                )
                for r in cur.fetchall():
                    m1 = member_by_uid.get(str(r["owner_user_id"]))
                    m2 = member_by_uid.get(str(r["user_id"]))
                    if m1 and m2:
                        _add_edge(m1, m2, "shared_documents", "collaboration", r["doc_count"], f"{r['doc_count']} shared document grant(s)")

            # 3. Substantive Research Discussions (`university_comments` between distinct researchers on posts)
            if clean_type in ("all", "collaborations_only", "research_discussions"):
                cur.execute(
                    """
                    SELECT
                        LEAST(c.author_id, p.author_id) AS m_low,
                        GREATEST(c.author_id, p.author_id) AS m_high,
                        COUNT(*)::INT AS exchanges
                    FROM university_comments c
                    INNER JOIN university_posts p ON p.id = c.post_id AND p.is_deleted = FALSE
                    WHERE c.author_id <> p.author_id
                      AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR c.created_at >= CAST(%s AS TIMESTAMPTZ))
                      AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR c.created_at <= CAST(%s AS TIMESTAMPTZ))
                    GROUP BY 1, 2
                    ORDER BY exchanges DESC
                    LIMIT 90
                    """,
                    (start_dt, start_dt, end_dt, end_dt),
                )
                for r in cur.fetchall():
                    _add_edge(int(r["m_low"]), int(r["m_high"]), "research_discussions", "collaboration", r["exchanges"], f"{r['exchanges']} discussion replies")

            # 4. Shared Research Corpus Overlap (2+ shared paper saves in library_saves)
            if clean_type in ("all", "collaborations_only", "co_saves"):
                cur.execute(
                    """
                    SELECT
                        ls1.member_id AS m_low,
                        ls2.member_id AS m_high,
                        COUNT(DISTINCT ls1.paper_id)::INT AS shared_papers
                    FROM library_saves ls1
                    INNER JOIN library_saves ls2
                        ON ls1.paper_id = ls2.paper_id AND ls1.member_id < ls2.member_id
                    WHERE (CAST(%s AS TIMESTAMPTZ) IS NULL OR ls1.created_at >= CAST(%s AS TIMESTAMPTZ))
                      AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR ls1.created_at <= CAST(%s AS TIMESTAMPTZ))
                    GROUP BY 1, 2
                    HAVING COUNT(DISTINCT ls1.paper_id) >= 3
                    ORDER BY shared_papers DESC
                    LIMIT 60
                    """,
                    (start_dt, start_dt, end_dt, end_dt),
                )
                for r in cur.fetchall():
                    _add_edge(int(r["m_low"]), int(r["m_high"]), "co_saves", "collaboration", r["shared_papers"], f"{r['shared_papers']} shared saved papers")

            # 5. Follows (explicitly labeled as Social Connection — NOT research collaboration)
            if clean_type in ("all", "social_only", "follows"):
                cur.execute(
                    """
                    SELECT follower_id, followee_id
                    FROM member_follows
                    WHERE (CAST(%s AS TIMESTAMPTZ) IS NULL OR created_at >= CAST(%s AS TIMESTAMPTZ))
                      AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR created_at <= CAST(%s AS TIMESTAMPTZ))
                    LIMIT 80
                    """,
                    (start_dt, start_dt, end_dt, end_dt),
                )
                for r in cur.fetchall():
                    _add_edge(int(r["follower_id"]), int(r["followee_id"]), "follows", "social", 1, "Follows researcher")

            # 6. Friendships (Social Connection)
            if clean_type in ("all", "social_only", "friendships"):
                cur.execute(
                    """
                    SELECT user_low_id, user_high_id
                    FROM friendships
                    WHERE (CAST(%s AS TIMESTAMPTZ) IS NULL OR created_at >= CAST(%s AS TIMESTAMPTZ))
                      AND (CAST(%s AS TIMESTAMPTZ) IS NULL OR created_at <= CAST(%s AS TIMESTAMPTZ))
                    """,
                    (start_dt, start_dt, end_dt, end_dt),
                )
                for r in cur.fetchall():
                    m1 = member_by_uid.get(str(r["user_low_id"]))
                    m2 = member_by_uid.get(str(r["user_high_id"]))
                    if m1 and m2:
                        _add_edge(m1, m2, "friendships", "social", 1, "Mutual friends")

            # 7. Group Memberships (Social Connection)
            if clean_type in ("all", "social_only", "groups"):
                cur.execute(
                    """
                    SELECT g.name AS group_name, gm1.user_id AS u1, gm2.user_id AS u2
                    FROM group_members gm1
                    INNER JOIN group_members gm2 ON gm1.group_id = gm2.group_id AND gm1.user_id < gm2.user_id
                    INNER JOIN groups g ON g.id = gm1.group_id
                    WHERE g.visibility = 'public'
                    LIMIT 60
                    """
                )
                for r in cur.fetchall():
                    m1 = member_by_uid.get(str(r["u1"]))
                    m2 = member_by_uid.get(str(r["u2"]))
                    if m1 and m2:
                        _add_edge(m1, m2, "groups", "social", 1, f"Group: {r['group_name']}")

            # Topic relationships
            cur.execute(
                """
                SELECT i1.name AS topic_a, i2.name AS topic_b, COUNT(*)::INT AS shared_posts
                FROM post_interests pi1
                INNER JOIN post_interests pi2 ON pi1.post_id = pi2.post_id AND pi1.interest_id < pi2.interest_id
                INNER JOIN interests i1 ON i1.id = pi1.interest_id
                INNER JOIN interests i2 ON i2.id = pi2.interest_id
                GROUP BY 1, 2
                ORDER BY shared_posts DESC
                LIMIT 18
                """
            )
            topic_edges = [dict(r) for r in cur.fetchall()]

            # Recorded external co-author entities summary (non-member publications)
            cur.execute(
                """
                SELECT canonical_name, departments, mention_count, jsonb_array_length(paper_ids) AS paper_count
                FROM author_entities
                ORDER BY paper_count DESC, mention_count DESC
                LIMIT 15
                """
            )
            author_entities = [dict(r) for r in cur.fetchall()]

    edges.sort(key=lambda e: (-e["weight"], e["collaboration_type"]))
    clipped_edges = edges[:limit_edges]

    node_deg: dict[int, int] = defaultdict(int)
    node_collab: dict[int, int] = defaultdict(int)
    counts_by_type: dict[str, int] = defaultdict(int)
    for e in clipped_edges:
        node_deg[e["source"]] += 1
        node_deg[e["target"]] += 1
        if e["category"] == "collaboration":
            node_collab[e["source"]] += e["weight"]
            node_collab[e["target"]] += e["weight"]
        counts_by_type[e["collaboration_type"]] += 1

    active_ids = set(node_deg.keys())
    if not active_ids and raw_members:
        for m in raw_members[:24]:
            if not clean_dept or str(m["department"]).upper() == clean_dept:
                active_ids.add(int(m["id"]))

    nodes = [
        {
            "id": int(m["id"]),
            "name": m["name"],
            "department": m["department"],
            "role": m["role"],
            "interests": (m.get("interests") or [])[:5],
            "degree": node_deg.get(int(m["id"]), 0),
            "collaboration_weight": node_collab.get(int(m["id"]), 0),
        }
        for m in raw_members
        if int(m["id"]) in active_ids
    ]

    return {
        "filters": {
            "department": clean_dept,
            "topic": clean_topic,
            "collaboration_type": clean_type,
            "date_range": win["date_range"],
            "date_from": win["date_from"],
            "date_to": win["date_to"],
        },
        "summary": {
            "total_nodes": len(nodes),
            "total_edges": len(clipped_edges),
            "real_collaboration_edges": sum(1 for e in clipped_edges if e["category"] == "collaboration"),
            "social_edges": sum(1 for e in clipped_edges if e["category"] == "social"),
            "cross_department_edges": sum(1 for e in clipped_edges if e["cross_department"]),
        },
        "counts_by_type": dict(counts_by_type),
        "nodes": nodes,
        "edges": clipped_edges,
        "topic_relationships": topic_edges,
        "author_entities": author_entities,
    }


def get_paper_analytics(
    store: Any,
    commons_dir: Path,
    *,
    department: str | None = None,
    topic: str | None = None,
    source: str | None = None,
    year: int | None = None,
    sort_by: str = "saves",
    q: str | None = None,
    limit: int = 40,
    offset: int = 0,
) -> dict[str, Any]:
    """Full paper analytics across PostgreSQL + DuckDB Parquet lakehouse."""
    clean_dept = department.strip().upper() if department and department.strip() else None
    clean_topic = topic.strip().lower() if topic and topic.strip() else None
    clean_source = source.strip().lower() if source and source.strip() else None
    clean_q = f"%{q.strip().lower()}%" if q and q.strip() else None

    sort_map = {
        "saves": "save_count DESC, discussion_count DESC, view_count DESC",
        "discussions": "discussion_count DESC, save_count DESC, view_count DESC",
        "views": "view_count DESC, save_count DESC",
        "shares": "share_count DESC, save_count DESC",
        "citations": "citation_in_degree DESC, pagerank DESC, save_count DESC",
        "recent": "created_at DESC, paper_id DESC",
    }
    order_clause = sort_map.get(sort_by, sort_map["saves"])

    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                WITH enriched AS (
                    SELECT
                        p.id AS paper_id,
                        CASE WHEN p.visibility = 'private' THEN '[Private User Document]' ELSE p.title END AS title,
                        p.authors,
                        p.source,
                        p.visibility,
                        p.published_year,
                        p.venue,
                        p.doi,
                        p.arxiv_id,
                        p.openalex_id,
                        p.page_count,
                        p.processing_status,
                        COALESCE(dp.department_tag, UPPER(COALESCE(p.extra_metadata->>'department', 'UNASSIGNED'))) AS department,
                        p.created_at,
                        (
                            (SELECT COUNT(*) FROM library_saves ls WHERE ls.paper_id = p.id) +
                            (SELECT COUNT(*) FROM user_saved_items usi INNER JOIN university_library_items uli ON uli.id = usi.library_item_id WHERE uli.paper_id = p.id)
                        )::INT AS save_count,
                        (
                            (SELECT COUNT(*) FROM university_posts up WHERE up.paper_id = p.id AND up.is_deleted = FALSE) +
                            (SELECT COUNT(*) FROM university_comments uc INNER JOIN university_posts up2 ON up2.id = uc.post_id WHERE up2.paper_id = p.id AND up2.is_deleted = FALSE)
                        )::INT AS discussion_count,
                        (
                            SELECT COUNT(*) FROM activity_events ae WHERE ae.paper_id = p.id AND ae.event_type = 'view'
                        )::INT AS view_count,
                        (
                            COALESCE((SELECT SUM(up.share_count) FROM university_posts up WHERE up.paper_id = p.id AND up.is_deleted = FALSE), 0) +
                            (SELECT COUNT(*) FROM content_shares cs WHERE cs.content_type IN ('paper', 'document') AND cs.content_id = p.id::text)
                        )::INT AS share_count,
                        COALESCE(pgm.pagerank, 0.0) AS pagerank,
                        COALESCE(pgm.in_degree, 0)::INT AS citation_in_degree
                    FROM papers p
                    LEFT JOIN dim_paper dp ON dp.paper_id = p.id
                    LEFT JOIN paper_graph_metrics pgm ON pgm.paper_id = p.id
                    WHERE (CAST(%s AS TEXT) IS NULL OR UPPER(COALESCE(dp.department_tag, COALESCE(p.extra_metadata->>'department', ''))) = CAST(%s AS TEXT))
                      AND (CAST(%s AS TEXT) IS NULL OR LOWER(p.source) = CAST(%s AS TEXT))
                      AND (CAST(%s AS INT) IS NULL OR p.published_year = CAST(%s AS INT))
                      AND (CAST(%s AS TEXT) IS NULL OR LOWER(p.title) LIKE CAST(%s AS TEXT) OR LOWER(COALESCE(p.abstract, '')) LIKE CAST(%s AS TEXT))
                      AND (
                        CAST(%s AS TEXT) IS NULL
                        OR LOWER(p.title) LIKE '%%' || CAST(%s AS TEXT) || '%%'
                        OR LOWER(COALESCE(p.abstract, '')) LIKE '%%' || CAST(%s AS TEXT) || '%%'
                        OR EXISTS (
                            SELECT 1 FROM activity_events ae2
                            WHERE ae2.paper_id = p.id AND LOWER(COALESCE(ae2.topic, '')) = CAST(%s AS TEXT)
                        )
                      )
                )
                SELECT *, COUNT(*) OVER()::INT AS full_count
                FROM enriched
                ORDER BY {order_clause}
                LIMIT %s OFFSET %s
                """,
                (
                    clean_dept, clean_dept,
                    clean_source, clean_source,
                    year, year,
                    clean_q, clean_q, clean_q,
                    clean_topic, clean_topic, clean_topic, clean_topic,
                    limit, offset,
                ),
            )
            rows = _iso_fields(cur.fetchall(), ("created_at",))
            total = int(rows[0].get("full_count") or 0) if rows else 0
            for r in rows:
                r.pop("full_count", None)

            # Publications by year (combining papers + external_catalog_records)
            cur.execute(
                """
                SELECT published_year AS year, COUNT(*)::INT AS count
                FROM papers
                WHERE published_year IS NOT NULL
                GROUP BY 1
                ORDER BY 1 ASC
                """
            )
            by_year = [dict(r) for r in cur.fetchall()]

            # Papers by department
            cur.execute(
                """
                SELECT COALESCE(department_tag, 'OTHER') AS department, COUNT(*)::INT AS count
                FROM dim_paper
                GROUP BY 1
                ORDER BY 2 DESC
                """
            )
            by_department = [dict(r) for r in cur.fetchall()]

            # Papers by topic (via activity_events + post_interests attached to papers)
            cur.execute(
                """
                SELECT LOWER(ae.topic) AS topic, COUNT(DISTINCT ae.paper_id)::INT AS papers
                FROM activity_events ae
                WHERE ae.topic IS NOT NULL AND ae.paper_id IS NOT NULL
                GROUP BY 1
                ORDER BY 2 DESC
                LIMIT 12
                """
            )
            by_topic = [dict(r) for r in cur.fetchall()]

            # Source breakdown (PostgreSQL library vs external catalog & RSS)
            cur.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM papers)::INT AS indexed_papers,
                    (SELECT COUNT(*) FROM papers WHERE source = 'university_library')::INT AS university_library_papers,
                    (SELECT COUNT(*) FROM papers WHERE source <> 'university_library')::INT AS ingested_external_pdfs,
                    (SELECT COUNT(*) FROM external_catalog_records)::INT AS external_catalog_records,
                    (SELECT COUNT(*) FROM rss_articles)::INT AS rss_articles
                """
            )
            source_summary = dict(cur.fetchone() or {})

    # DuckDB Parquet cross-check over papers_catalog.parquet & paper_citations.parquet
    duckdb_papers: dict[str, Any] = {"duckdb_enabled": False}
    cat_pq = commons_dir / "papers_catalog.parquet"
    cit_pq = commons_dir / "paper_citations.parquet"
    if cat_pq.is_file():
        con = duckdb.connect(":memory:")
        try:
            c_path = str(cat_pq.resolve()).replace("'", "''")
            by_src = con.execute(
                f"SELECT source, COUNT(*) AS cnt FROM read_parquet('{c_path}') GROUP BY 1 ORDER BY 2 DESC"
            ).fetchall()
            cit_stats = None
            if cit_pq.is_file():
                p_path = str(cit_pq.resolve()).replace("'", "''")
                row = con.execute(
                    f"SELECT COUNT(*) AS edges, COUNT(*) FILTER (WHERE is_internal) AS internal_edges FROM read_parquet('{p_path}')"
                ).fetchone()
                cit_stats = {"citation_edges": int(row[0]), "internal_edges": int(row[1])}
            duckdb_papers = {
                "duckdb_enabled": True,
                "parquet_sources": [{"source": r[0], "count": int(r[1])} for r in by_src],
                "parquet_citations": cit_stats,
            }
        finally:
            con.close()

    return {
        "total": total,
        "items": rows,
        "by_year": by_year,
        "by_department": by_department,
        "by_topic": by_topic,
        "source_summary": source_summary,
        "duckdb_paper_lakehouse": duckdb_papers,
    }


def get_paper_detail_admin(store: Any, paper_id: int) -> dict[str, Any] | None:
    """Return bibliographic metadata + impact stats for an administrator (never leaks private user document text)."""
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    p.id AS paper_id,
                    CASE WHEN p.visibility = 'private' THEN '[Private User Document]' ELSE p.title END AS title,
                    CASE WHEN p.visibility = 'private' THEN '[]'::jsonb ELSE p.authors END AS authors,
                    CASE WHEN p.visibility = 'private' THEN 'Abstract hidden (private user upload).' ELSE p.abstract END AS abstract,
                    p.source, p.visibility, p.venue, p.published_year, p.published_date,
                    p.doi, p.arxiv_id, p.openalex_id, p.page_count, p.processing_status,
                    p.processing_error, p.ocr_pages, p.created_at,
                    COALESCE(pgm.pagerank, 0.0) AS pagerank,
                    COALESCE(pgm.in_degree, 0) AS citation_in_degree,
                    COALESCE(pgm.out_degree, 0) AS citation_out_degree,
                    (SELECT COUNT(*) FROM passages ps WHERE ps.paper_id = p.id)::INT AS chunk_count
                FROM papers p
                LEFT JOIN paper_graph_metrics pgm ON pgm.paper_id = p.id
                WHERE p.id = %s
                """,
                (paper_id,),
            )
            row = cur.fetchone()
            if not row:
                return None
            paper = _iso_fields([row], ("created_at",))[0]

            cur.execute(
                """
                SELECT id, title, department, upvotes, created_at
                FROM university_posts
                WHERE paper_id = %s AND is_deleted = FALSE
                ORDER BY created_at DESC
                LIMIT 8
                """,
                (paper_id,),
            )
            paper["discussions"] = _iso_fields(cur.fetchall(), ("created_at",))
            return paper


def get_member_permitted_profile(store: Any, user_id: str) -> dict[str, Any] | None:
    """Permitted public profile, summary counts, report status & admin audit trail (no passwords/DMs/private notes)."""
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    up.user_id, up.email, up.full_name, up.university_id, up.role,
                    up.department, up.batch_year, up.bio, up.homepage_url, up.publications_url,
                    up.avatar_url, up.interests, up.skills, up.topics,
                    COALESCE(up.is_blocked, FALSE) AS is_blocked,
                    up.blocked_reason, up.blocked_at, up.created_at,
                    um.id AS member_id,
                    COALESCE(um.spam_review_status, 'clear') AS spam_review_status
                FROM user_profiles up
                LEFT JOIN university_members um ON um.user_id = up.user_id
                WHERE up.user_id = %s
                """,
                (user_id,),
            )
            prof = cur.fetchone()
            if not prof:
                return None
            profile = _iso_fields([prof], ("created_at", "blocked_at"))[0]
            mid = profile.get("member_id")

            cur.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM user_activity ua WHERE ua.user_id = %s)::INT AS activity_count,
                    (SELECT COUNT(*) FROM friendships f WHERE f.user_low_id = %s OR f.user_high_id = %s)::INT AS friends_count,
                    (SELECT COUNT(*) FROM user_sessions us WHERE us.user_id = %s AND us.expires_at > NOW())::INT AS active_sessions,
                    (
                        SELECT COUNT(*)
                        FROM post_reports pr
                        INNER JOIN university_posts p ON p.id = pr.post_id
                        INNER JOIN university_members m ON m.id = p.author_id
                        WHERE m.user_id = %s
                    )::INT AS reports_received
                """,
                (user_id, user_id, user_id, user_id, user_id),
            )
            counts = dict(cur.fetchone() or {})

            recent_posts: list[dict[str, Any]] = []
            recent_public_saves: list[dict[str, Any]] = []
            if mid is not None:
                cur.execute(
                    """
                    SELECT id, title, department, upvotes, created_at
                    FROM university_posts
                    WHERE author_id = %s AND is_deleted = FALSE
                    ORDER BY created_at DESC
                    LIMIT 8
                    """,
                    (mid,),
                )
                recent_posts = _iso_fields(cur.fetchall(), ("created_at",))
                cur.execute(
                    """
                    SELECT p.id AS paper_id, p.title, ls.created_at
                    FROM library_saves ls
                    INNER JOIN papers p ON p.id = ls.paper_id
                    WHERE ls.member_id = %s AND p.visibility = 'public'
                    ORDER BY ls.created_at DESC
                    LIMIT 8
                    """,
                    (mid,),
                )
                recent_public_saves = _iso_fields(cur.fetchall(), ("created_at",))

            cur.execute(
                """
                SELECT id, admin_email, action_type, details, created_at
                FROM admin_audit_logs
                WHERE target_type = 'user' AND target_id = %s
                ORDER BY created_at DESC
                LIMIT 15
                """,
                (user_id,),
            )
            audit_history = _iso_fields(cur.fetchall(), ("created_at",))

    return {
        "profile": profile,
        "summary": counts,
        "recent_posts": recent_posts,
        "recent_public_saves": recent_public_saves,
        "moderation_history": audit_history,
    }


def get_pipeline_health(store: Any, settings: Any) -> dict[str, Any]:
    """Inspect real DB, pgvector, PDF/OCR ingestion, external connectors, and Parquet status without secrets."""
    commons_dir = settings.data_dir / "commons"
    manifest_path = commons_dir / "collection_manifest.json"
    manifest: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}

    db_ok = False
    pgvector_version = None
    counts: dict[str, Any] = {}
    failed_papers: list[dict[str, Any]] = []
    try:
        with store._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
                vrow = cur.fetchone()
                db_ok = True
                pgvector_version = str(vrow["extversion"]) if vrow else None
                cur.execute(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM papers)::INT AS total_papers,
                        (SELECT COUNT(*) FROM papers WHERE processing_status = 'processed')::INT AS processed_papers,
                        (SELECT COUNT(*) FROM papers WHERE processing_status = 'failed')::INT AS failed_papers,
                        (SELECT COUNT(*) FROM papers WHERE jsonb_array_length(COALESCE(ocr_pages, '[]'::jsonb)) > 0)::INT AS ocr_applied_papers,
                        (SELECT COUNT(*) FROM passages)::INT AS indexed_passages,
                        (SELECT COUNT(*) FROM document_pages)::INT AS extracted_pages,
                        (SELECT COUNT(*) FROM external_catalog_records)::INT AS external_catalog_records,
                        (SELECT COUNT(*) FROM rss_articles)::INT AS rss_articles,
                        (SELECT COUNT(*) FROM dedup_clusters)::INT AS dedup_clusters,
                        (SELECT COUNT(*) FROM dedup_record_links)::INT AS duplicate_links,
                        (SELECT COUNT(*) FROM author_entities)::INT AS author_entities,
                        (SELECT COUNT(*) FROM paper_graph_metrics)::INT AS pagerank_papers,
                        (SELECT COUNT(*) FROM external_search_cache WHERE expires_at > NOW())::INT AS active_search_caches,
                        (SELECT MAX(updated_at) FROM papers) AS last_paper_sync,
                        (SELECT MAX(computed_at) FROM trend_snapshots) AS last_trend_run
                    """
                )
                row = dict(cur.fetchone() or {})
                counts = _iso_fields([row], ("last_paper_sync", "last_trend_run"))[0]
                cur.execute(
                    """
                    SELECT id, title, source, processing_error, created_at
                    FROM papers
                    WHERE processing_status = 'failed'
                    ORDER BY created_at DESC
                    LIMIT 20
                    """
                )
                failed_papers = _iso_fields(cur.fetchall(), ("created_at",))
    except Exception:
        db_ok = False

    parquet_files = list(commons_dir.glob("*.parquet")) if commons_dir.is_dir() else []
    scholarly = manifest.get("scholarly_fetch") or {}
    s2_info = scholarly.get("semantic_scholar") or {}
    s2_statuses = [str(s) for s in (s2_info.get("statuses") or [])]
    s2_configured = bool(getattr(settings, "semantic_scholar_api_key", None))
    gemini_configured = bool(getattr(settings, "gemini_api_key", None))
    refreshes = manifest.get("incremental_refreshes") or []
    last_refresh = refreshes[-1] if isinstance(refreshes, list) and refreshes else None

    subsystems = [
        {
            "name": "PostgreSQL 16 Database",
            "status": "Healthy" if db_ok else "Failed",
            "details": f"{counts.get('total_papers', 0)} papers · {counts.get('indexed_passages', 0)} passages",
            "last_sync": counts.get("last_paper_sync"),
        },
        {
            "name": "pgvector HNSW Index",
            "status": "Healthy" if (db_ok and pgvector_version and counts.get("indexed_passages", 0) > 0) else ("Delayed" if db_ok else "Failed"),
            "details": f"Extension v{pgvector_version or 'missing'} · 384-d embeddings active",
            "last_sync": counts.get("last_paper_sync"),
        },
        {
            "name": "PDF Extraction & Chunker",
            "status": "Failed" if counts.get("failed_papers", 0) > 0 else ("Healthy" if counts.get("processed_papers", 0) > 0 else "Delayed"),
            "details": f"{counts.get('processed_papers', 0)} processed · {counts.get('failed_papers', 0)} failed · {counts.get('extracted_pages', 0)} pages",
            "last_sync": counts.get("last_paper_sync"),
        },
        {
            "name": "Tesseract OCR Pipeline",
            "status": "Healthy" if counts.get("processed_papers", 0) > 0 else "Delayed",
            "details": f"{counts.get('ocr_applied_papers', 0)} scanned PDF(s) OCR-recovered",
            "last_sync": counts.get("last_paper_sync"),
        },
        {
            "name": "BGE-small Embedding Service",
            "status": "Healthy" if counts.get("indexed_passages", 0) > 0 else "Delayed",
            "details": f"Model {getattr(settings, 'embedding_model', 'bge-small')} · {counts.get('indexed_passages', 0)} vectors",
            "last_sync": counts.get("last_paper_sync"),
        },
        {
            "name": "OpenAlex Ingestion",
            "status": "Healthy" if int(scholarly.get("openalex_candidates") or 0) > 0 else "Delayed",
            "details": f"{scholarly.get('openalex_candidates', 0)} candidates fetched · {counts.get('external_catalog_records', 0)} catalog rows",
            "last_sync": last_refresh.get("timestamp") if isinstance(last_refresh, dict) else counts.get("last_paper_sync"),
        },
        {
            "name": "arXiv Ingestion",
            "status": "Healthy" if int(scholarly.get("arxiv_candidates") or 0) > 0 else "Delayed",
            "details": f"{scholarly.get('arxiv_candidates', 0)} candidates fetched",
            "last_sync": last_refresh.get("timestamp") if isinstance(last_refresh, dict) else counts.get("last_paper_sync"),
        },
        {
            "name": "Semantic Scholar Connector",
            "status": (
                "Healthy" if s2_configured and int(s2_info.get("sampled_count") or 0) > 0
                else ("Delayed" if s2_statuses else ("Healthy" if s2_configured else "Not configured"))
            ),
            "details": (
                f"API key configured · {s2_info.get('sampled_count', 0)} records"
                if s2_configured
                else f"No API key configured (rate-limited public fallback: {', '.join(s2_statuses[:2]) or 'idle'})"
            ),
            "last_sync": last_refresh.get("timestamp") if isinstance(last_refresh, dict) else None,
        },
        {
            "name": "RSS & Dedup Worker",
            "status": "Healthy" if counts.get("rss_articles", 0) > 0 else "Delayed",
            "details": f"{counts.get('rss_articles', 0)} RSS articles · {counts.get('dedup_clusters', 0)} dedup clusters ({counts.get('duplicate_links', 0)} links)",
            "last_sync": counts.get("last_trend_run") or (last_refresh.get("timestamp") if isinstance(last_refresh, dict) else None),
        },
        {
            "name": "DuckDB Parquet Lakehouse",
            "status": "Healthy" if len(parquet_files) > 0 else "Delayed",
            "details": f"{len(parquet_files)} Parquet datasets ready",
            "last_sync": last_refresh.get("timestamp") if isinstance(last_refresh, dict) else counts.get("last_paper_sync"),
        },
        {
            "name": "Dual-LLM Inference Config",
            "status": "Healthy" if gemini_configured else "Running",
            "details": f"Local {getattr(settings, 'lm_studio_model', 'qwen')} · External Gemini {'configured' if gemini_configured else 'not configured'}",
            "last_sync": None,
        },
    ]

    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "subsystems": subsystems,
        "metrics": counts,
        "failed_documents": failed_papers,
        "manifest_errors": s2_statuses,
        "recent_refreshes": refreshes[-5:] if isinstance(refreshes, list) else [],
    }


def save_evaluation_run(store: Any, *, run_by_user_id: str | None, results: dict[str, Any]) -> None:
    """Persist benchmark output into `evaluation_runs` for institutional audit & history."""
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO evaluation_runs (run_by_user_id, dataset_summary, results)
                VALUES (%s, %s, %s)
                """,
                (
                    run_by_user_id,
                    Jsonb(results.get("dataset") or {}),
                    Jsonb(results),
                ),
            )
        conn.commit()


def get_evaluation_reports(store: Any, commons_dir: Path) -> dict[str, Any]:
    """Return latest stored benchmark evaluation (without fabricating scores) + historical run log."""
    latest: dict[str, Any] | None = None
    eval_file = commons_dir / "evaluation_results.json"
    if eval_file.is_file():
        try:
            latest = json.loads(eval_file.read_text(encoding="utf-8"))
        except Exception:
            latest = None

    history: list[dict[str, Any]] = []
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT e.id, e.evaluated_at, e.dataset_summary, e.results,
                       COALESCE(up.full_name, 'System CLI') AS run_by_name
                FROM evaluation_runs e
                LEFT JOIN user_profiles up ON up.user_id = e.run_by_user_id
                ORDER BY e.evaluated_at DESC, e.id DESC
                LIMIT 15
                """
            )
            history = _iso_fields(cur.fetchall(), ("evaluated_at",))

    if latest is None and history:
        latest = history[0].get("results")

    return {
        "latest": latest,
        "history": history,
    }
