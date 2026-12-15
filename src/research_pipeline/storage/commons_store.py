"""Repository implementing personalized interests, feed ranking, social posts, researchers, and doc ACLs."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import math
from pathlib import Path
import re
from typing import Any

from psycopg.types.json import Jsonb

from research_pipeline.db.seed_interests import (
    DEFAULT_RECOMMENDATION_WEIGHTS,
    match_interest_slugs_for_text,
)
from research_pipeline.extraction.pymupdf_extractor import extract_pdf
from research_pipeline.storage.postgres_store import PostgresVectorStore

_ACTION_WEIGHT_COLUMN: dict[str, str] = {
    "onboarding_interest": "weight_onboarding_interest",
    "view": "weight_view",
    "meaningful_read": "weight_meaningful_read",
    "upvote": "weight_upvote",
    "remove_upvote": "weight_upvote",
    "save": "weight_save",
    "unsave": "weight_save",
    "comment": "weight_comment",
    "share": "weight_share",
    "follow": "weight_follow",
    "unfollow": "weight_follow",
    "hide": "weight_hide",
    "unhide": "weight_hide",
    "report": "weight_report",
}


class CommonsRepository:
    """High-level normalized PostgreSQL operations for Chanakya Research Commons."""

    def __init__(self, store: PostgresVectorStore) -> None:
        self.store = store

    def _connect(self):
        return self.store._connect(with_vector=False)

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _get_or_create_member_id(self, cur, user_id: str) -> int:
        cur.execute("SELECT id FROM university_members WHERE user_id = %s LIMIT 1", (user_id,))
        row = cur.fetchone()
        if row:
            return int(row["id"])
        cur.execute(
            """
            SELECT user_id, email, full_name, role, department, bio, interests, homepage_url, publications_url
            FROM user_profiles
            WHERE user_id = %s
            """,
            (user_id,),
        )
        prof = cur.fetchone()
        if not prof:
            raise ValueError("Authenticated user profile not found.")
        return self.store._ensure_member_row(
            cur,
            user_id=user_id,
            email=str(prof["email"]),
            full_name=str(prof["full_name"]),
            role=str(prof.get("role") or "student"),
            department=prof.get("department"),
            bio=prof.get("bio"),
            interests=list(prof.get("interests") or []),
            homepage_url=prof.get("homepage_url"),
            publications_url=prof.get("publications_url"),
        )

    def _load_weights(self, cur, user_id: str | None = None) -> dict[str, float]:
        """Load the automatic system-wide behavioral weights (no manual per-user overrides)."""
        merged = dict(DEFAULT_RECOMMENDATION_WEIGHTS)
        cur.execute("SELECT * FROM recommendation_settings WHERE user_id IS NULL LIMIT 1")
        global_row = cur.fetchone()
        if global_row:
            for k in merged:
                if global_row.get(k) is not None:
                    merged[k] = float(global_row[k])
        return merged

    @staticmethod
    def _automatic_alpha_profile(
        base: dict[str, float],
        *,
        interaction_count: int,
        has_explicit: bool,
        has_behavioral: bool,
        has_following: bool,
    ) -> dict[str, float]:
        """Compute normalized adaptive ranking weights automatically from interaction maturity."""
        maturity = min(1.0, max(0, interaction_count) / 25.0) if has_behavioral else 0.0
        beh_w = 0.04 + 0.24 * maturity if has_behavioral else 0.0
        exp_w = (0.34 - 0.08 * maturity) if has_explicit else 0.0
        topic_w = (0.18 - 0.04 * maturity) if has_explicit else 0.08
        follow_w = 0.14 if has_following else 0.02
        pop_w = 0.22 - 0.10 * maturity
        fresh_w = 0.22 - 0.10 * maturity

        raw_alphas = {
            "alpha_explicit": exp_w,
            "alpha_behavioral": beh_w,
            "alpha_topic_similarity": topic_w,
            "alpha_popularity": pop_w,
            "alpha_freshness": fresh_w,
            "alpha_following": follow_w,
        }
        total = sum(raw_alphas.values()) or 1.0
        normalized = {k: round(v / total, 4) for k, v in raw_alphas.items()}
        normalized["alpha_diversity_penalty"] = float(base.get("alpha_diversity_penalty", 0.12))
        return normalized

    def _apply_behavioral_delta(
        self,
        cur,
        *,
        user_id: str,
        interest_ids: list[int],
        delta: float,
    ) -> None:
        if not interest_ids or abs(delta) < 1e-9:
            return
        for iid in set(interest_ids):
            cur.execute(
                """
                INSERT INTO user_interest_scores (
                    user_id, interest_id, explicit_score, behavioral_score, total_score
                )
                VALUES (%s, %s, 0.0, %s, %s)
                ON CONFLICT (user_id, interest_id) DO UPDATE SET
                    behavioral_score = GREATEST(-25.0, LEAST(80.0, user_interest_scores.behavioral_score + EXCLUDED.behavioral_score)),
                    total_score = user_interest_scores.explicit_score + GREATEST(-25.0, LEAST(80.0, user_interest_scores.behavioral_score + EXCLUDED.behavioral_score)),
                    updated_at = NOW()
                """,
                (user_id, int(iid), float(delta), float(delta)),
            )

    def _post_interest_ids(self, cur, post_id: int) -> list[int]:
        cur.execute("SELECT interest_id FROM post_interests WHERE post_id = %s", (post_id,))
        rows = [int(r["interest_id"]) for r in cur.fetchall()]
        if rows:
            return rows
        cur.execute(
            "SELECT title, body, tags, department FROM university_posts WHERE id = %s",
            (post_id,),
        )
        post = cur.fetchone()
        if not post:
            return []
        matches = match_interest_slugs_for_text(
            title=str(post.get("title") or ""),
            body=str(post.get("body") or ""),
            tags=list(post.get("tags") or []),
            department=str(post.get("department") or ""),
        )
        cur.execute("SELECT id, slug FROM interests")
        slug_map = {str(r["slug"]): int(r["id"]) for r in cur.fetchall()}
        ids: list[int] = []
        for slug, rel in matches:
            iid = slug_map.get(slug)
            if iid is not None:
                ids.append(iid)
                cur.execute(
                    "INSERT INTO post_interests (post_id, interest_id, relevance) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    (post_id, iid, float(rel)),
                )
        return ids

    # ── Interests & Onboarding ────────────────────────────────────────────────

    def list_interests(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, slug, name, description, keywords, sort_order
                    FROM interests
                    ORDER BY sort_order ASC, id ASC
                    """
                )
                return list(cur.fetchall())

    def get_user_interests(self, user_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT onboarding_completed FROM user_profiles WHERE user_id = %s",
                    (user_id,),
                )
                prof = cur.fetchone()
                onboarding_completed = bool(prof["onboarding_completed"]) if prof else False

                cur.execute(
                    """
                    SELECT i.id, i.slug, i.name, i.description, ui.weight
                    FROM user_interests ui
                    INNER JOIN interests i ON i.id = ui.interest_id
                    WHERE ui.user_id = %s
                    ORDER BY i.sort_order ASC, i.id ASC
                    """,
                    (user_id,),
                )
                selected = list(cur.fetchall())

                cur.execute(
                    """
                    SELECT i.slug, i.name, s.explicit_score, s.behavioral_score, s.total_score
                    FROM user_interest_scores s
                    INNER JOIN interests i ON i.id = s.interest_id
                    WHERE s.user_id = %s
                    ORDER BY s.total_score DESC
                    """,
                    (user_id,),
                )
                scores = list(cur.fetchall())

        return {
            "onboarding_completed": onboarding_completed,
            "interests": selected,
            "scores": scores,
        }

    def set_user_interests(
        self,
        user_id: str,
        *,
        interest_ids: list[int] | None = None,
        interest_slugs: list[str] | None = None,
        mark_onboarding_complete: bool = True,
    ) -> dict[str, Any]:
        raw_ids = [int(x) for x in (interest_ids or [])]
        raw_slugs = [str(s).strip().lower() for s in (interest_slugs or []) if str(s).strip()]

        with self._connect() as conn:
            with conn.cursor() as cur:
                resolved_rows: list[dict[str, Any]] = []
                if raw_ids:
                    cur.execute(
                        "SELECT id, slug, name, description FROM interests WHERE id = ANY(%s) ORDER BY sort_order ASC",
                        (raw_ids,),
                    )
                    resolved_rows = list(cur.fetchall())
                elif raw_slugs:
                    cur.execute(
                        """
                        SELECT id, slug, name, description
                        FROM interests
                        WHERE slug = ANY(%s) OR LOWER(name) = ANY(%s)
                        ORDER BY sort_order ASC
                        """,
                        (raw_slugs, raw_slugs),
                    )
                    resolved_rows = list(cur.fetchall())

                if not resolved_rows:
                    raise ValueError("Please select at least one valid research interest.")

                weights = self._load_weights(cur, user_id)
                explicit_w = float(weights.get("weight_onboarding_interest", 2.0))

                cur.execute("DELETE FROM user_interests WHERE user_id = %s", (user_id,))
                cur.executemany(
                    "INSERT INTO user_interests (user_id, interest_id, weight) VALUES (%s, %s, %s)",
                    [(user_id, int(r["id"]), explicit_w) for r in resolved_rows],
                )

                # Reset explicit component for deselected interests, keep learned behavioral scores
                cur.execute(
                    """
                    UPDATE user_interest_scores
                    SET explicit_score = 0.0,
                        total_score = behavioral_score,
                        updated_at = NOW()
                    WHERE user_id = %s
                    """,
                    (user_id,),
                )
                for r in resolved_rows:
                    cur.execute(
                        """
                        INSERT INTO user_interest_scores (
                            user_id, interest_id, explicit_score, behavioral_score, total_score
                        )
                        VALUES (%s, %s, %s, 0.0, %s)
                        ON CONFLICT (user_id, interest_id) DO UPDATE SET
                            explicit_score = EXCLUDED.explicit_score,
                            total_score = EXCLUDED.explicit_score + user_interest_scores.behavioral_score,
                            updated_at = NOW()
                        """,
                        (user_id, int(r["id"]), explicit_w, explicit_w),
                    )

                names = [str(r["name"]) for r in resolved_rows]
                cur.execute(
                    """
                    UPDATE user_profiles
                    SET interests = %s,
                        onboarding_completed = CASE WHEN %s THEN TRUE ELSE onboarding_completed END,
                        updated_at = NOW()
                    WHERE user_id = %s
                    """,
                    (Jsonb(names), mark_onboarding_complete, user_id),
                )
                cur.execute(
                    "UPDATE university_members SET interests = %s WHERE user_id = %s",
                    (Jsonb(names), user_id),
                )
                cur.execute(
                    """
                    INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight)
                    VALUES (%s, 'onboarding_interest', 'interests', %s, %s, %s)
                    """,
                    (
                        user_id,
                        ",".join(str(r["slug"]) for r in resolved_rows),
                        Jsonb({"interest_ids": [int(r["id"]) for r in resolved_rows], "names": names}),
                        explicit_w,
                    ),
                )
            conn.commit()
        return self.get_user_interests(user_id)

    # ── Automatic Recommendation Policy & User Activity Tracking ─────────────

    def get_recommendation_settings(self, user_id: str | None) -> dict[str, Any]:
        """Return read-only automatic scoring policy and current adaptive alpha weights."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                base = self._load_weights(cur, user_id)
                interaction_count = 0
                has_explicit = False
                has_behavioral = False
                has_following = False
                if user_id:
                    cur.execute(
                        "SELECT COUNT(*) AS cnt FROM user_activity WHERE user_id = %s AND action_type != 'onboarding_interest'",
                        (user_id,),
                    )
                    interaction_count = int(cur.fetchone()["cnt"])
                    cur.execute("SELECT 1 FROM user_interests WHERE user_id = %s LIMIT 1", (user_id,))
                    has_explicit = cur.fetchone() is not None
                    cur.execute(
                        "SELECT 1 FROM user_interest_scores WHERE user_id = %s AND ABS(behavioral_score) > 0.01 LIMIT 1",
                        (user_id,),
                    )
                    has_behavioral = cur.fetchone() is not None
                    cur.execute(
                        """
                        SELECT 1 FROM member_follows mf
                        INNER JOIN university_members um ON um.id = mf.follower_id
                        WHERE um.user_id = %s LIMIT 1
                        """,
                        (user_id,),
                    )
                    has_following = cur.fetchone() is not None
                adaptive = self._automatic_alpha_profile(
                    base,
                    interaction_count=interaction_count,
                    has_explicit=has_explicit,
                    has_behavioral=has_behavioral,
                    has_following=has_following,
                )
                return {**base, **adaptive, "mode": "automatic", "interaction_count": interaction_count}

    def record_user_activity(
        self,
        user_id: str,
        *,
        action_type: str,
        target_type: str,
        target_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                weights = self._load_weights(cur, user_id)
                weight_col = _ACTION_WEIGHT_COLUMN.get(action_type)
                w = float(weights.get(weight_col, 0.0)) if weight_col else 0.0
                sign = -1.0 if action_type in {"remove_upvote", "unsave", "unfollow", "unhide"} else 1.0
                effective_w = sign * w

                cur.execute(
                    """
                    INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id, action_type, target_type, target_id, weight, created_at
                    """,
                    (user_id, action_type, target_type, str(target_id), Jsonb(metadata or {}), effective_w),
                )
                row = dict(cur.fetchone())

                if target_type == "post" and str(target_id).isdigit():
                    pid = int(target_id)
                    interest_ids = self._post_interest_ids(cur, pid)
                    if action_type == "meaningful_read":
                        cur.execute(
                            """
                            INSERT INTO post_views (post_id, user_id, dwell_seconds, meaningful_read)
                            VALUES (%s, %s, %s, TRUE)
                            ON CONFLICT (post_id, user_id) DO UPDATE SET
                                dwell_seconds = GREATEST(post_views.dwell_seconds, EXCLUDED.dwell_seconds),
                                meaningful_read = TRUE,
                                updated_at = NOW()
                            """,
                            (pid, user_id, int((metadata or {}).get("dwell_seconds", 30))),
                        )
                    elif action_type == "view":
                        cur.execute(
                            """
                            INSERT INTO post_views (post_id, user_id, dwell_seconds, meaningful_read)
                            VALUES (%s, %s, %s, FALSE)
                            ON CONFLICT (post_id, user_id) DO UPDATE SET
                                dwell_seconds = GREATEST(post_views.dwell_seconds, EXCLUDED.dwell_seconds),
                                updated_at = NOW()
                            """,
                            (pid, user_id, int((metadata or {}).get("dwell_seconds", 5))),
                        )
                    self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=interest_ids, delta=effective_w)
            conn.commit()
        return row

    # ── Personalized Feed Engine ──────────────────────────────────────────────

    def _hydrate_posts(
        self,
        cur,
        rows: list[dict[str, Any]],
        *,
        user_id: str | None,
    ) -> list[dict[str, Any]]:
        if not rows:
            return []
        post_ids = [int(r["id"]) for r in rows]

        cur.execute(
            """
            SELECT pi.post_id, i.id AS interest_id, i.slug, i.name, pi.relevance
            FROM post_interests pi
            INNER JOIN interests i ON i.id = pi.interest_id
            WHERE pi.post_id = ANY(%s)
            """,
            (post_ids,),
        )
        interests_by_post: dict[int, list[dict[str, Any]]] = {}
        for r in cur.fetchall():
            interests_by_post.setdefault(int(r["post_id"]), []).append(
                {
                    "id": int(r["interest_id"]),
                    "slug": str(r["slug"]),
                    "name": str(r["name"]),
                    "relevance": float(r["relevance"]),
                }
            )

        cur.execute(
            "SELECT post_id, COUNT(*) AS cnt FROM university_comments WHERE post_id = ANY(%s) GROUP BY post_id",
            (post_ids,),
        )
        comment_counts = {int(r["post_id"]): int(r["cnt"]) for r in cur.fetchall()}

        cur.execute(
            "SELECT post_id, COUNT(*) AS cnt FROM saved_posts WHERE post_id = ANY(%s) GROUP BY post_id",
            (post_ids,),
        )
        save_counts = {int(r["post_id"]): int(r["cnt"]) for r in cur.fetchall()}

        voted_set: set[int] = set()
        saved_set: set[int] = set()
        hidden_set: set[int] = set()
        reported_set: set[int] = set()
        followed_author_ids: set[int] = set()
        viewer_member_id: int | None = None

        if user_id:
            cur.execute("SELECT id FROM university_members WHERE user_id = %s LIMIT 1", (user_id,))
            m = cur.fetchone()
            viewer_member_id = int(m["id"]) if m else None

            cur.execute("SELECT post_id FROM post_votes WHERE user_id = %s AND post_id = ANY(%s)", (user_id, post_ids))
            voted_set = {int(r["post_id"]) for r in cur.fetchall()}

            cur.execute("SELECT post_id FROM saved_posts WHERE user_id = %s AND post_id = ANY(%s)", (user_id, post_ids))
            saved_set = {int(r["post_id"]) for r in cur.fetchall()}

            cur.execute("SELECT post_id FROM hidden_posts WHERE user_id = %s AND post_id = ANY(%s)", (user_id, post_ids))
            hidden_set = {int(r["post_id"]) for r in cur.fetchall()}

            cur.execute("SELECT post_id FROM post_reports WHERE user_id = %s AND post_id = ANY(%s)", (user_id, post_ids))
            reported_set = {int(r["post_id"]) for r in cur.fetchall()}

            if viewer_member_id is not None:
                cur.execute(
                    "SELECT followee_id FROM member_follows WHERE follower_id = %s",
                    (viewer_member_id,),
                )
                followed_author_ids = {int(r["followee_id"]) for r in cur.fetchall()}

        hydrated: list[dict[str, Any]] = []
        for r in rows:
            pid = int(r["id"])
            author_id = int(r["author_id"])
            item = dict(r)
            item["id"] = pid
            item["author_id"] = author_id
            item["comment_count"] = comment_counts.get(pid, 0)
            item["save_count"] = save_counts.get(pid, 0)
            item["post_interests"] = interests_by_post.get(pid, [])
            item["user_upvoted"] = pid in voted_set
            item["user_saved"] = pid in saved_set
            item["user_hidden"] = pid in hidden_set
            item["user_reported"] = pid in reported_set
            item["author_followed"] = author_id in followed_author_ids
            item["is_owner"] = bool(user_id and r.get("author_user_id") == user_id)
            hydrated.append(item)
        return hydrated

    def get_feed(
        self,
        *,
        user_id: str | None,
        section: str = "for_you",
        limit: int = 20,
        offset: int = 0,
        query: str | None = None,
        paper_id: int | None = None,
    ) -> dict[str, Any]:
        """Compute an account-independent personalized feed for the requested section."""
        sec = (section or "for_you").strip().lower()
        clean_q = (query or "").strip().lower()

        with self._connect() as conn:
            with conn.cursor() as cur:
                where_parts = ["p.is_deleted = FALSE", "LOWER(m.email) NOT LIKE 'promo.acct%%'"]
                params: list[Any] = []

                if clean_q:
                    where_parts.append(
                        "(LOWER(p.title) LIKE %s OR LOWER(p.body) LIKE %s OR LOWER(p.department) LIKE %s)"
                    )
                    like_q = f"%{clean_q}%"
                    params.extend([like_q, like_q, like_q])
                if paper_id is not None:
                    where_parts.append("p.paper_id = %s")
                    params.append(int(paper_id))

                if sec == "saved":
                    if not user_id:
                        return {"section": sec, "total": 0, "items": []}
                    where_parts.append(
                        "EXISTS (SELECT 1 FROM saved_posts sp WHERE sp.post_id = p.id AND sp.user_id = %s)"
                    )
                    params.append(user_id)
                elif sec == "not_interested":
                    if not user_id:
                        return {"section": sec, "total": 0, "items": []}
                    where_parts.append(
                        "(EXISTS (SELECT 1 FROM hidden_posts hp WHERE hp.post_id = p.id AND hp.user_id = %s) "
                        "OR EXISTS (SELECT 1 FROM post_reports pr WHERE pr.post_id = p.id AND pr.user_id = %s))"
                    )
                    params.extend([user_id, user_id])
                else:
                    if user_id:
                        where_parts.append(
                            "NOT EXISTS (SELECT 1 FROM hidden_posts hp WHERE hp.post_id = p.id AND hp.user_id = %s)"
                        )
                        where_parts.append(
                            "NOT EXISTS (SELECT 1 FROM post_reports pr WHERE pr.post_id = p.id AND pr.user_id = %s)"
                        )
                        params.extend([user_id, user_id])

                    if sec == "following":
                        if not user_id:
                            return {"section": sec, "total": 0, "items": []}
                        cur.execute("SELECT id FROM university_members WHERE user_id = %s LIMIT 1", (user_id,))
                        m = cur.fetchone()
                        viewer_mid = int(m["id"]) if m else None
                        where_parts.append(
                            """(
                                (CAST(%s AS INTEGER) IS NOT NULL AND EXISTS (
                                    SELECT 1 FROM member_follows mf
                                    WHERE mf.follower_id = CAST(%s AS INTEGER) AND mf.followee_id = p.author_id
                                ))
                                OR EXISTS (
                                    SELECT 1 FROM user_followed_topics uft
                                    WHERE uft.user_id = %s
                                      AND (
                                        LOWER(p.tags::text) LIKE '%%' || LOWER(uft.topic) || '%%'
                                        OR LOWER(p.title) LIKE '%%' || LOWER(uft.topic) || '%%'
                                        OR LOWER(p.body) LIKE '%%' || LOWER(uft.topic) || '%%'
                                      )
                                )
                            )"""
                        )
                        params.extend([viewer_mid, viewer_mid, user_id])

                where_sql = " AND ".join(where_parts)
                order_sql = (
                    "ORDER BY p.created_at DESC, p.id DESC"
                    if sec in {"latest", "following", "saved", "not_interested"}
                    else "ORDER BY p.created_at DESC, p.upvotes DESC, p.id DESC"
                )
                cand_limit = 750 if sec in {"for_you", "trending", "related"} else 250
                cur.execute(
                    f"""
                    SELECT
                        p.id, p.author_id, p.department, p.title, p.body, p.tags,
                        p.paper_id, p.link_url, p.upvotes, p.share_count, p.created_at, p.updated_at,
                        m.name AS author_name, m.role AS author_role, m.department AS author_department,
                        m.user_id AS author_user_id, m.email AS author_email,
                        pa.title AS paper_title, pa.page_count AS paper_page_count,
                        pa.visibility AS paper_visibility, pa.owner_user_id AS paper_owner_user_id
                    FROM university_posts p
                    INNER JOIN university_members m ON m.id = p.author_id
                    LEFT JOIN papers pa ON pa.id = p.paper_id
                    WHERE {where_sql}
                    {order_sql}
                    LIMIT %s
                    """,
                    (*params, cand_limit),
                )
                candidates = list(cur.fetchall())
                # Hide linked private papers' metadata if viewer cannot access that paper
                for row in candidates:
                    if row.get("paper_id") and row.get("paper_visibility") != "public":
                        if not user_id or row.get("paper_owner_user_id") != user_id:
                            if not user_id or not self.store.user_can_access_document(int(row["paper_id"]), user_id):
                                row["paper_id"] = None
                                row["paper_title"] = None
                                row["paper_page_count"] = None

                hydrated = self._hydrate_posts(cur, candidates, user_id=user_id)
                if not hydrated:
                    return {"section": sec, "total": 0, "items": []}

                # Gather user-specific signals ONLY for this `user_id` and compute automatic alphas
                base_weights = self._load_weights(cur, user_id)
                explicit_ids: set[int] = set()
                explicit_keywords: set[str] = set()
                followed_topics: list[str] = []
                behav_by_interest: dict[int, float] = {}
                impressions_recent: dict[int, int] = {}
                interaction_count = 0

                if user_id:
                    cur.execute(
                        "SELECT COUNT(*) AS cnt FROM user_activity WHERE user_id = %s AND action_type != 'onboarding_interest'",
                        (user_id,),
                    )
                    interaction_count = int(cur.fetchone()["cnt"])

                    cur.execute(
                        """
                        SELECT i.id, i.keywords
                        FROM user_interests ui
                        INNER JOIN interests i ON i.id = ui.interest_id
                        WHERE ui.user_id = %s
                        """,
                        (user_id,),
                    )
                    for r in cur.fetchall():
                        explicit_ids.add(int(r["id"]))
                        for kw in r.get("keywords") or []:
                            explicit_keywords.add(str(kw).lower())

                    cur.execute("SELECT topic FROM user_followed_topics WHERE user_id = %s", (user_id,))
                    followed_topics = [str(r["topic"]).strip().lower() for r in cur.fetchall() if str(r.get("topic") or "").strip()]
                    explicit_keywords.update(followed_topics)

                    cur.execute(
                        "SELECT interest_id, behavioral_score FROM user_interest_scores WHERE user_id = %s",
                        (user_id,),
                    )
                    behav_by_interest = {
                        int(r["interest_id"]): float(r["behavioral_score"]) for r in cur.fetchall()
                    }

                    cur.execute(
                        """
                        SELECT post_id, COUNT(*) AS cnt
                        FROM feed_impressions
                        WHERE user_id = %s AND created_at >= NOW() - INTERVAL '24 hours'
                        GROUP BY post_id
                        """,
                        (user_id,),
                    )
                    impressions_recent = {int(r["post_id"]): int(r["cnt"]) for r in cur.fetchall()}

                weights = self._automatic_alpha_profile(
                    base_weights,
                    interaction_count=interaction_count,
                    has_explicit=bool(explicit_ids) or bool(followed_topics),
                    has_behavioral=any(abs(v) > 0.01 for v in behav_by_interest.values()),
                    has_following=any(it["author_followed"] for it in hydrated) or bool(followed_topics),
                )

                # Normalization baselines across candidate pool
                max_pop = max(
                    math.log1p(
                        max(0, int(it["upvotes"]))
                        + 1.5 * int(it["comment_count"])
                        + 1.5 * int(it["save_count"])
                        + 1.2 * int(it.get("share_count") or 0)
                    )
                    for it in hydrated
                ) or 1.0
                max_abs_behav = max((abs(v) for v in behav_by_interest.values()), default=1.0) or 1.0
                newest_ts = max(
                    it["created_at"].timestamp() if hasattr(it["created_at"], "timestamp") else newest_ts_fallback
                    for newest_ts_fallback in [0.0]
                    for it in hydrated
                )

                for it in hydrated:
                    p_ints = it["post_interests"]
                    matched_names: list[str] = []
                    exp_sum = 0.0
                    beh_sum = 0.0
                    for pi in p_ints:
                        iid = int(pi["id"])
                        rel = float(pi["relevance"])
                        if iid in explicit_ids:
                            exp_sum += rel
                            matched_names.append(str(pi["name"]))
                        if iid in behav_by_interest:
                            beh_sum += (behav_by_interest[iid] / max_abs_behav) * rel

                    exp_norm = min(1.0, exp_sum / max(1.0, len(p_ints))) if explicit_ids else 0.0
                    beh_norm = max(-1.0, min(1.0, beh_sum / max(1.0, len(p_ints))))

                    text_blob = (
                        f"{it['title']} {it['body']} {' '.join(str(t) for t in (it.get('tags') or []))}"
                    ).lower()
                    matched_topics = [tp for tp in followed_topics if tp in text_blob]
                    kw_hits = sum(1 for kw in explicit_keywords if kw in text_blob)
                    topic_norm = min(1.0, kw_hits / 3.0) if explicit_keywords else 0.0

                    raw_pop = math.log1p(
                        max(0, int(it["upvotes"]))
                        + 1.5 * int(it["comment_count"])
                        + 1.5 * int(it["save_count"])
                        + 1.2 * int(it.get("share_count") or 0)
                    )
                    pop_norm = raw_pop / max_pop

                    created_ts = (
                        it["created_at"].timestamp()
                        if hasattr(it["created_at"], "timestamp")
                        else newest_ts
                    )
                    age_days = max(0.0, (newest_ts - created_ts) / 86400.0)
                    fresh_norm = math.exp(-age_days / 28.0)

                    follow_norm = 1.0 if (it["author_followed"] or matched_topics) else 0.0
                    imp_count = impressions_recent.get(int(it["id"]), 0)
                    repeat_pen = (min(imp_count, 3) / 3.0) * float(weights["alpha_diversity_penalty"])

                    if sec == "trending":
                        score = 0.58 * pop_norm + 0.32 * fresh_norm + 0.10 * exp_norm
                    elif sec == "related":
                        score = 0.45 * exp_norm + 0.30 * beh_norm + 0.25 * topic_norm
                    elif sec in {"latest", "following", "saved", "not_interested"}:
                        score = fresh_norm + 0.05 * pop_norm
                    else:
                        score = (
                            float(weights["alpha_explicit"]) * exp_norm
                            + float(weights["alpha_behavioral"]) * beh_norm
                            + float(weights["alpha_topic_similarity"]) * topic_norm
                            + float(weights["alpha_popularity"]) * pop_norm
                            + float(weights["alpha_freshness"]) * fresh_norm
                            + float(weights["alpha_following"]) * follow_norm
                            + (0.10 if matched_topics else 0.0)
                            - repeat_pen
                        )

                    reasons: list[str] = []
                    if matched_names:
                        reasons.append(f"Matches: {', '.join(matched_names[:2])}")
                    if matched_topics:
                        reasons.append(f"Followed topic: {matched_topics[0]}")
                    if it["author_followed"]:
                        reasons.append(f"Following {it['author_name']}")
                    if beh_norm > 0.25 and not matched_names:
                        reasons.append("Based on your recent activity")
                    if sec == "trending" or pop_norm >= 0.72:
                        reasons.append("Trending discussion")
                    if not reasons:
                        reasons.append(f"{it['department']} research community")

                    it["recommendation_score"] = round(score, 4)
                    it["matched_interests"] = matched_names
                    it["matched_followed_topics"] = matched_topics
                    it["why_recommended"] = " · ".join(reasons[:2])

                # Apply author, topic & title diversity reranking for personalized `for_you` / `related`
                if sec in {"for_you", "related"}:
                    hydrated.sort(key=lambda x: x["recommendation_score"], reverse=True)
                    reranked: list[dict[str, Any]] = []
                    pool = hydrated[:180]
                    author_seen: dict[int, int] = {}
                    dept_seen: dict[str, int] = {}
                    title_seen: set[str] = set()
                    remaining = list(pool)
                    while remaining and len(reranked) < offset + limit:
                        best_idx = 0
                        best_adj = float("-inf")
                        window = remaining[: min(30, len(remaining))]
                        for idx, cand in enumerate(window):
                            a_pen = 0.08 * author_seen.get(int(cand["author_id"]), 0)
                            d_pen = 0.04 * dept_seen.get(str(cand["department"]), 0)
                            t_key = str(cand.get("title") or "").strip().lower()
                            t_pen = 0.35 if t_key in title_seen else 0.0
                            adj = float(cand["recommendation_score"]) - a_pen - d_pen - t_pen
                            if adj > best_adj:
                                best_adj = adj
                                best_idx = idx
                        picked = remaining.pop(best_idx)
                        author_seen[int(picked["author_id"])] = author_seen.get(int(picked["author_id"]), 0) + 1
                        dept_seen[str(picked["department"])] = dept_seen.get(str(picked["department"]), 0) + 1
                        title_seen.add(str(picked.get("title") or "").strip().lower())
                        reranked.append(picked)
                    ordered_all = reranked + remaining + hydrated[180:]
                elif sec == "trending":
                    trending_sorted = sorted(hydrated, key=lambda x: x["recommendation_score"], reverse=True)
                    seen_titles: set[str] = set()
                    deduped: list[dict[str, Any]] = []
                    tail_dups: list[dict[str, Any]] = []
                    for it in trending_sorted:
                        t_key = str(it.get("title") or "").strip().lower()
                        if t_key in seen_titles:
                            tail_dups.append(it)
                        else:
                            seen_titles.add(t_key)
                            deduped.append(it)
                    ordered_all = deduped + tail_dups
                else:
                    ordered_all = hydrated

                page_items = ordered_all[offset : offset + limit]

                # Record user impressions for `for_you` (at most once per 10 minutes per user/post)
                if user_id and sec == "for_you" and page_items:
                    cur.executemany(
                        """
                        INSERT INTO feed_impressions (user_id, post_id, feed_section, rank_position, score)
                        SELECT %s, %s, %s, %s, %s
                        WHERE NOT EXISTS (
                            SELECT 1 FROM feed_impressions fi
                            WHERE fi.user_id = %s AND fi.post_id = %s
                              AND fi.created_at >= NOW() - INTERVAL '10 minutes'
                        )
                        """,
                        [
                            (
                                user_id,
                                int(it["id"]),
                                sec,
                                offset + pos + 1,
                                float(it.get("recommendation_score") or 0.0),
                                user_id,
                                int(it["id"]),
                            )
                            for pos, it in enumerate(page_items)
                        ],
                    )
                    conn.commit()

                return {
                    "section": sec,
                    "total": len(ordered_all),
                    "items": page_items,
                }

    # ── Posts CRUD & Social Actions ───────────────────────────────────────────

    def create_post(
        self,
        *,
        user_id: str,
        title: str,
        body: str,
        department: str,
        tags: list[str] | None = None,
        interest_ids: list[int] | None = None,
        paper_id: int | None = None,
        link_url: str | None = None,
    ) -> dict[str, Any]:
        clean_title = title.strip()
        clean_body = body.strip()
        clean_dept = (department or "CSE").strip().upper()
        clean_tags = [str(t).strip() for t in (tags or []) if str(t).strip()]
        clean_link = link_url.strip() if link_url and link_url.strip() else None

        with self._connect() as conn:
            with conn.cursor() as cur:
                author_id = self._get_or_create_member_id(cur, user_id)
                valid_paper_id = None
                paper_sha = None
                if paper_id is not None:
                    if not self.store.user_can_access_document(int(paper_id), user_id):
                        raise PermissionError("Cannot attach a private document you do not have access to.")
                    cur.execute("SELECT id, sha256 FROM papers WHERE id = %s", (int(paper_id),))
                    p = cur.fetchone()
                    if p:
                        valid_paper_id = int(p["id"])
                        paper_sha = str(p["sha256"])

                cur.execute(
                    """
                    INSERT INTO university_posts (
                        author_id, department, title, body, tags, paper_id, paper_sha256, link_url, upvotes, created_at, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 0, NOW(), NOW())
                    RETURNING id
                    """,
                    (author_id, clean_dept, clean_title, clean_body, Jsonb(clean_tags), valid_paper_id, paper_sha, clean_link),
                )
                post_id = int(cur.fetchone()["id"])

                if interest_ids:
                    cur.executemany(
                        "INSERT INTO post_interests (post_id, interest_id, relevance) VALUES (%s, %s, 1.0) ON CONFLICT DO NOTHING",
                        [(post_id, int(iid)) for iid in interest_ids],
                    )
                else:
                    self._post_interest_ids(cur, post_id)
            conn.commit()
        detail = self.get_post_detail(post_id, user_id=user_id, record_view=False)
        assert detail is not None
        return detail

    def update_post(
        self,
        post_id: int,
        *,
        user_id: str,
        title: str | None = None,
        body: str | None = None,
        department: str | None = None,
        tags: list[str] | None = None,
        interest_ids: list[int] | None = None,
        link_url: str | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT p.id, p.title, p.body, p.department, p.tags, p.link_url, m.user_id AS owner_user_id
                    FROM university_posts p
                    INNER JOIN university_members m ON m.id = p.author_id
                    WHERE p.id = %s AND p.is_deleted = FALSE
                    """,
                    (post_id,),
                )
                post = cur.fetchone()
                if not post:
                    raise LookupError(f"Post #{post_id} not found.")
                if post.get("owner_user_id") != user_id:
                    raise PermissionError("You can only edit your own posts.")

                next_link = post.get("link_url") if link_url is None else (link_url.strip() or None)
                cur.execute(
                    """
                    UPDATE university_posts
                    SET title = %s,
                        body = %s,
                        department = %s,
                        tags = %s,
                        link_url = %s,
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (
                        (title or post["title"]).strip(),
                        (body or post["body"]).strip(),
                        (department or post["department"]).strip().upper(),
                        Jsonb(tags if tags is not None else list(post.get("tags") or [])),
                        next_link,
                        post_id,
                    ),
                )
                if interest_ids is not None:
                    cur.execute("DELETE FROM post_interests WHERE post_id = %s", (post_id,))
                    if interest_ids:
                        cur.executemany(
                            "INSERT INTO post_interests (post_id, interest_id, relevance) VALUES (%s, %s, 1.0) ON CONFLICT DO NOTHING",
                            [(post_id, int(iid)) for iid in interest_ids],
                        )
                    else:
                        self._post_interest_ids(cur, post_id)
            conn.commit()
        detail = self.get_post_detail(post_id, user_id=user_id, record_view=False)
        assert detail is not None
        return detail

    def delete_post(self, post_id: int, *, user_id: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT p.id, m.user_id AS owner_user_id
                    FROM university_posts p
                    INNER JOIN university_members m ON m.id = p.author_id
                    WHERE p.id = %s AND p.is_deleted = FALSE
                    """,
                    (post_id,),
                )
                post = cur.fetchone()
                if not post:
                    return False
                if post.get("owner_user_id") != user_id:
                    raise PermissionError("You can only delete your own posts.")
                cur.execute("UPDATE university_posts SET is_deleted = TRUE, updated_at = NOW() WHERE id = %s", (post_id,))
            conn.commit()
        return True

    def get_post_detail(
        self,
        post_id: int,
        *,
        user_id: str | None = None,
        record_view: bool = True,
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        p.id, p.author_id, p.department, p.title, p.body, p.tags,
                        p.paper_id, p.link_url, p.upvotes, p.share_count, p.created_at, p.updated_at,
                        m.name AS author_name, m.role AS author_role, m.department AS author_department,
                        m.user_id AS author_user_id, m.email AS author_email,
                        pa.title AS paper_title, pa.page_count AS paper_page_count,
                        pa.visibility AS paper_visibility, pa.owner_user_id AS paper_owner_user_id
                    FROM university_posts p
                    INNER JOIN university_members m ON m.id = p.author_id
                    LEFT JOIN papers pa ON pa.id = p.paper_id
                    WHERE p.id = %s AND p.is_deleted = FALSE
                    """,
                    (post_id,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                if row.get("paper_id") and row.get("paper_visibility") != "public":
                    if not user_id or not self.store.user_can_access_document(int(row["paper_id"]), user_id):
                        row["paper_id"] = None
                        row["paper_title"] = None
                        row["paper_page_count"] = None

                hydrated = self._hydrate_posts(cur, [dict(row)], user_id=user_id)[0]
                cur.execute(
                    """
                    SELECT
                        c.id, c.post_id, c.author_id, c.parent_comment_id, c.body, c.upvotes, c.created_at,
                        m.name AS author_name, m.role AS author_role, m.department AS author_department
                    FROM university_comments c
                    INNER JOIN university_members m ON m.id = c.author_id
                    WHERE c.post_id = %s
                    ORDER BY c.created_at ASC, c.id ASC
                    """,
                    (post_id,),
                )
                hydrated["comments"] = list(cur.fetchall())

                if record_view and user_id:
                    weights = self._load_weights(cur, user_id)
                    w = float(weights.get("weight_view", 1.0))
                    cur.execute(
                        """
                        INSERT INTO post_views (post_id, user_id, dwell_seconds, meaningful_read)
                        VALUES (%s, %s, 5, FALSE)
                        ON CONFLICT (post_id, user_id) DO UPDATE SET updated_at = NOW()
                        """,
                        (post_id, user_id),
                    )
                    cur.execute(
                        """
                        INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight)
                        VALUES (%s, 'view', 'post', %s, '{}'::jsonb, %s)
                        """,
                        (user_id, str(post_id), w),
                    )
                    interest_ids = self._post_interest_ids(cur, post_id)
                    self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=interest_ids, delta=w)
                    conn.commit()
                return hydrated

    def toggle_upvote(self, post_id: int, *, user_id: str, upvote: bool) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, upvotes FROM university_posts WHERE id = %s AND is_deleted = FALSE", (post_id,))
                post = cur.fetchone()
                if not post:
                    raise LookupError(f"Post #{post_id} not found.")

                weights = self._load_weights(cur, user_id)
                w = float(weights.get("weight_upvote", 4.0))
                interest_ids = self._post_interest_ids(cur, post_id)

                if upvote:
                    cur.execute(
                        "INSERT INTO post_votes (post_id, user_id) VALUES (%s, %s) ON CONFLICT (post_id, user_id) DO NOTHING RETURNING id",
                        (post_id, user_id),
                    )
                    inserted = cur.fetchone() is not None
                    if inserted:
                        cur.execute(
                            "UPDATE university_posts SET upvotes = upvotes + 1 WHERE id = %s RETURNING upvotes",
                            (post_id,),
                        )
                        new_upvotes = int(cur.fetchone()["upvotes"])
                        cur.execute(
                            "INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight) VALUES (%s, 'upvote', 'post', %s, '{}'::jsonb, %s)",
                            (user_id, str(post_id), w),
                        )
                        self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=interest_ids, delta=w)
                    else:
                        new_upvotes = int(post["upvotes"])
                    upvoted_state = True
                else:
                    cur.execute(
                        "DELETE FROM post_votes WHERE post_id = %s AND user_id = %s RETURNING id",
                        (post_id, user_id),
                    )
                    deleted = cur.fetchone() is not None
                    if deleted:
                        cur.execute(
                            "UPDATE university_posts SET upvotes = GREATEST(0, upvotes - 1) WHERE id = %s RETURNING upvotes",
                            (post_id,),
                        )
                        new_upvotes = int(cur.fetchone()["upvotes"])
                        cur.execute(
                            "INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight) VALUES (%s, 'remove_upvote', 'post', %s, '{}'::jsonb, %s)",
                            (user_id, str(post_id), -w),
                        )
                        self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=interest_ids, delta=-w)
                    else:
                        new_upvotes = int(post["upvotes"])
                    upvoted_state = False
            conn.commit()
        return {"post_id": post_id, "upvoted": upvoted_state, "upvotes": new_upvotes}

    def toggle_save(self, post_id: int, *, user_id: str, save: bool) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM university_posts WHERE id = %s AND is_deleted = FALSE", (post_id,))
                if not cur.fetchone():
                    raise LookupError(f"Post #{post_id} not found.")
                weights = self._load_weights(cur, user_id)
                w = float(weights.get("weight_save", 5.0))
                interest_ids = self._post_interest_ids(cur, post_id)

                if save:
                    cur.execute(
                        "INSERT INTO saved_posts (post_id, user_id) VALUES (%s, %s) ON CONFLICT (post_id, user_id) DO NOTHING RETURNING id",
                        (post_id, user_id),
                    )
                    if cur.fetchone():
                        cur.execute(
                            "INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight) VALUES (%s, 'save', 'post', %s, '{}'::jsonb, %s)",
                            (user_id, str(post_id), w),
                        )
                        self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=interest_ids, delta=w)
                    state = True
                else:
                    cur.execute(
                        "DELETE FROM saved_posts WHERE post_id = %s AND user_id = %s RETURNING id",
                        (post_id, user_id),
                    )
                    if cur.fetchone():
                        cur.execute(
                            "INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight) VALUES (%s, 'unsave', 'post', %s, '{}'::jsonb, %s)",
                            (user_id, str(post_id), -w),
                        )
                        self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=interest_ids, delta=-w)
                    state = False
            conn.commit()
        return {"post_id": post_id, "saved": state}

    def add_comment(
        self,
        post_id: int,
        *,
        user_id: str,
        body: str,
        parent_comment_id: int | None = None,
    ) -> dict[str, Any]:
        clean = body.strip()
        if not clean:
            raise ValueError("Comment body cannot be empty.")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM university_posts WHERE id = %s AND is_deleted = FALSE", (post_id,))
                if not cur.fetchone():
                    raise LookupError(f"Post #{post_id} not found.")
                author_id = self._get_or_create_member_id(cur, user_id)
                cur.execute(
                    """
                    INSERT INTO university_comments (post_id, author_id, parent_comment_id, body, upvotes, created_at)
                    VALUES (%s, %s, %s, %s, 0, NOW())
                    RETURNING id, post_id, author_id, parent_comment_id, body, upvotes, created_at
                    """,
                    (post_id, author_id, parent_comment_id, clean),
                )
                comment = dict(cur.fetchone())
                cur.execute("SELECT name, role, department FROM university_members WHERE id = %s", (author_id,))
                author = cur.fetchone()
                comment["author_name"] = author["name"]
                comment["author_role"] = author["role"]
                comment["author_department"] = author["department"]

                weights = self._load_weights(cur, user_id)
                w = float(weights.get("weight_comment", 3.0))
                cur.execute(
                    "INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight) VALUES (%s, 'comment', 'post', %s, '{}'::jsonb, %s)",
                    (user_id, str(post_id), w),
                )
                interest_ids = self._post_interest_ids(cur, post_id)
                self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=interest_ids, delta=w)
            conn.commit()
        return comment

    def share_post(self, post_id: int, *, user_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, share_count FROM university_posts WHERE id = %s AND is_deleted = FALSE",
                    (post_id,),
                )
                post = cur.fetchone()
                if not post:
                    raise LookupError(f"Post #{post_id} not found.")

                cur.execute(
                    """
                    SELECT 1 FROM user_activity
                    WHERE user_id = %s AND action_type = 'share' AND target_type = 'post' AND target_id = %s
                    LIMIT 1
                    """,
                    (user_id, str(post_id)),
                )
                already_shared = cur.fetchone() is not None
                if already_shared:
                    return {
                        "post_id": post_id,
                        "share_count": int(post["share_count"]),
                        "already_shared": True,
                    }

                cur.execute(
                    "UPDATE university_posts SET share_count = share_count + 1 WHERE id = %s RETURNING share_count",
                    (post_id,),
                )
                row = cur.fetchone()
                weights = self._load_weights(cur, user_id)
                w = float(weights.get("weight_share", 4.0))
                cur.execute(
                    "INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight) VALUES (%s, 'share', 'post', %s, '{}'::jsonb, %s)",
                    (user_id, str(post_id), w),
                )
                interest_ids = self._post_interest_ids(cur, post_id)
                self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=interest_ids, delta=w)
            conn.commit()
        return {"post_id": post_id, "share_count": int(row["share_count"]), "already_shared": False}

    def toggle_hide(self, post_id: int, *, user_id: str, hide: bool, reason: str | None = None) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM university_posts WHERE id = %s", (post_id,))
                if not cur.fetchone():
                    raise LookupError(f"Post #{post_id} not found.")
                weights = self._load_weights(cur, user_id)
                w = float(weights.get("weight_hide", -5.0))
                interest_ids = self._post_interest_ids(cur, post_id)
                if hide:
                    cur.execute(
                        "INSERT INTO hidden_posts (user_id, post_id, reason) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING RETURNING post_id",
                        (user_id, post_id, reason),
                    )
                    if cur.fetchone():
                        cur.execute(
                            "INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight) VALUES (%s, 'hide', 'post', %s, %s, %s)",
                            (user_id, str(post_id), Jsonb({"reason": reason}), w),
                        )
                        self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=interest_ids, delta=w)
                else:
                    cur.execute(
                        "DELETE FROM hidden_posts WHERE user_id = %s AND post_id = %s RETURNING post_id",
                        (user_id, post_id),
                    )
                    if cur.fetchone():
                        cur.execute(
                            "INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight) VALUES (%s, 'unhide', 'post', %s, '{}'::jsonb, %s)",
                            (user_id, str(post_id), -w),
                        )
                        self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=interest_ids, delta=-w)
            conn.commit()
        return {"post_id": post_id, "hidden": hide}

    def report_post(self, post_id: int, *, user_id: str, reason: str, details: str | None = None) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM university_posts WHERE id = %s", (post_id,))
                if not cur.fetchone():
                    raise LookupError(f"Post #{post_id} not found.")
                weights = self._load_weights(cur, user_id)
                w = float(weights.get("weight_report", -8.0))
                cur.execute(
                    """
                    INSERT INTO post_reports (user_id, post_id, reason, details)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (user_id, post_id) DO UPDATE SET reason = EXCLUDED.reason, details = EXCLUDED.details
                    RETURNING id
                    """,
                    (user_id, post_id, reason.strip(), (details or "").strip() or None),
                )
                cur.execute(
                    "INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight) VALUES (%s, 'report', 'post', %s, %s, %s)",
                    (user_id, str(post_id), Jsonb({"reason": reason}), w),
                )
                interest_ids = self._post_interest_ids(cur, post_id)
                self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=interest_ids, delta=w)
            conn.commit()
        return {"post_id": post_id, "reported": True}

    # ── Researchers Discovery & Follows ───────────────────────────────────────

    def list_researchers(
        self,
        *,
        user_id: str | None = None,
        query: str | None = None,
        department: str | None = None,
        suggested_only: bool = False,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                viewer_member_id: int | None = None
                following_ids: set[int] = set()
                user_interest_terms: set[str] = set()
                user_dept: str | None = None

                if user_id:
                    cur.execute("SELECT id FROM university_members WHERE user_id = %s LIMIT 1", (user_id,))
                    m = cur.fetchone()
                    if m:
                        viewer_member_id = int(m["id"])
                        cur.execute("SELECT followee_id FROM member_follows WHERE follower_id = %s", (viewer_member_id,))
                        following_ids = {int(r["followee_id"]) for r in cur.fetchall()}
                    cur.execute("SELECT department, interests FROM user_profiles WHERE user_id = %s", (user_id,))
                    prof = cur.fetchone()
                    if prof:
                        user_dept = prof.get("department")
                        for name in prof.get("interests") or []:
                            user_interest_terms.add(str(name).lower())
                    cur.execute(
                        "SELECT i.keywords FROM user_interests ui INNER JOIN interests i ON i.id = ui.interest_id WHERE ui.user_id = %s",
                        (user_id,),
                    )
                    for r in cur.fetchall():
                        for kw in r.get("keywords") or []:
                            user_interest_terms.add(str(kw).lower())

                where = ["LOWER(m.email) NOT LIKE 'promo.acct%%'"]
                params: list[Any] = []
                if query and query.strip():
                    q_like = f"%{query.strip().lower()}%"
                    where.append("(LOWER(m.name) LIKE %s OR LOWER(m.department) LIKE %s OR LOWER(COALESCE(m.bio, '')) LIKE %s OR LOWER(m.interests::text) LIKE %s)")
                    params.extend([q_like, q_like, q_like, q_like])
                if department and department.strip():
                    where.append("UPPER(m.department) = %s")
                    params.append(department.strip().upper())

                cur.execute(
                    f"""
                    SELECT
                        m.id, m.member_key, m.user_id, m.name, m.email, m.role, m.department,
                        m.interests, m.bio, m.homepage_url, m.publications_url, m.avatar_url,
                        m.skills, m.topics, m.joined_at,
                        (SELECT COUNT(*) FROM member_follows mf WHERE mf.followee_id = m.id) AS followers_count,
                        (SELECT COUNT(*) FROM university_posts up WHERE up.author_id = m.id AND up.is_deleted = FALSE) AS posts_count,
                        CASE WHEN m.user_id IS NOT NULL THEN (
                            SELECT COUNT(*) FROM friendships f
                            WHERE f.user_low_id = m.user_id OR f.user_high_id = m.user_id
                        ) ELSE 0 END AS friends_count
                    FROM university_members m
                    WHERE {' AND '.join(where)}
                    ORDER BY followers_count DESC, m.id ASC
                    LIMIT 200
                    """,
                    tuple(params),
                )
                members = list(cur.fetchall())

                friend_uids: set[str] = set()
                if user_id:
                    cur.execute(
                        """
                        SELECT CASE WHEN user_low_id = %s THEN user_high_id ELSE user_low_id END AS fid
                        FROM friendships
                        WHERE user_low_id = %s OR user_high_id = %s
                        """,
                        (user_id, user_id, user_id),
                    )
                    friend_uids = {str(r["fid"]) for r in cur.fetchall()}

                results: list[dict[str, Any]] = []
                for m in members:
                    mid = int(m["id"])
                    if suggested_only and (mid == viewer_member_id or mid in following_ids):
                        continue
                    blob = " ".join(str(x).lower() for x in (m.get("interests") or [])) + " " + str(m.get("bio") or "").lower()
                    shared = sum(1 for term in user_interest_terms if term in blob)
                    dept_match = 1 if (user_dept and str(m["department"]).upper() == str(user_dept).upper()) else 0
                    affinity = round(shared * 2.0 + dept_match * 1.5 + math.log1p(int(m["followers_count"])) * 0.4, 3)

                    item = dict(m)
                    item["is_following"] = mid in following_ids
                    item["is_friend"] = bool(m.get("user_id") and str(m["user_id"]) in friend_uids)
                    item["is_self"] = (viewer_member_id is not None and mid == viewer_member_id)
                    item["affinity_score"] = affinity
                    results.append(item)

                if suggested_only or user_interest_terms:
                    results.sort(key=lambda r: (r["affinity_score"], r["followers_count"]), reverse=True)
                return results[:limit]

    def get_researcher_profile(self, member_id: int, *, user_id: str | None = None) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        m.id, m.member_key, m.user_id, m.name, m.email, m.role, m.department,
                        m.interests, m.bio, m.homepage_url, m.publications_url, m.joined_at,
                        (SELECT COUNT(*) FROM member_follows mf WHERE mf.followee_id = m.id) AS followers_count,
                        (SELECT COUNT(*) FROM member_follows mf WHERE mf.follower_id = m.id) AS following_count,
                        (SELECT COUNT(*) FROM university_posts up WHERE up.author_id = m.id AND up.is_deleted = FALSE) AS posts_count
                    FROM university_members m
                    WHERE m.id = %s
                    """,
                    (member_id,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                prof = dict(row)
                is_following = False
                if user_id:
                    cur.execute("SELECT id FROM university_members WHERE user_id = %s LIMIT 1", (user_id,))
                    vm = cur.fetchone()
                    if vm:
                        cur.execute(
                            "SELECT 1 FROM member_follows WHERE follower_id = %s AND followee_id = %s",
                            (int(vm["id"]), member_id),
                        )
                        is_following = cur.fetchone() is not None
                prof["is_following"] = is_following
                prof["is_self"] = bool(user_id and prof.get("user_id") == user_id)

                cur.execute(
                    """
                    SELECT p.id, p.author_id, p.department, p.title, p.body, p.tags,
                           p.paper_id, p.link_url, p.upvotes, p.share_count, p.created_at, p.updated_at,
                           m.name AS author_name, m.role AS author_role, m.department AS author_department,
                           m.user_id AS author_user_id, m.email AS author_email,
                           pa.title AS paper_title, pa.page_count AS paper_page_count,
                           pa.visibility AS paper_visibility, pa.owner_user_id AS paper_owner_user_id
                    FROM university_posts p
                    INNER JOIN university_members m ON m.id = p.author_id
                    LEFT JOIN papers pa ON pa.id = p.paper_id
                    WHERE p.author_id = %s AND p.is_deleted = FALSE
                    ORDER BY p.created_at DESC
                    LIMIT 25
                    """,
                    (member_id,),
                )
                rows = list(cur.fetchall())
                for row in rows:
                    if row.get("paper_id") and row.get("paper_visibility") != "public":
                        if not user_id or row.get("paper_owner_user_id") != user_id:
                            if not user_id or not self.store.user_can_access_document(int(row["paper_id"]), user_id):
                                row["paper_id"] = None
                                row["paper_title"] = None
                                row["paper_page_count"] = None
                prof["recent_posts"] = self._hydrate_posts(cur, rows, user_id=user_id)

                cur.execute(
                    """
                    SELECT DISTINCT p.id, p.title, p.source, p.published_year
                    FROM library_saves ls
                    INNER JOIN papers p ON p.id = ls.paper_id
                    WHERE ls.member_id = %s AND p.visibility = 'public'
                    ORDER BY p.id DESC
                    LIMIT 10
                    """,
                    (member_id,),
                )
                prof["saved_public_papers"] = [dict(r) for r in cur.fetchall()]

                cur.execute(
                    """
                    SELECT m2.id, m2.name, m2.department, m2.role,
                           COUNT(DISTINCT ls2.paper_id) AS shared_papers
                    FROM member_follows mf
                    INNER JOIN university_members m2 ON m2.id = mf.followee_id
                    LEFT JOIN library_saves ls1 ON ls1.member_id = mf.follower_id
                    LEFT JOIN library_saves ls2 ON ls2.member_id = m2.id AND ls2.paper_id = ls1.paper_id
                    WHERE mf.follower_id = %s AND m2.id != %s
                    GROUP BY m2.id, m2.name, m2.department, m2.role
                    ORDER BY shared_papers DESC, m2.id ASC
                    LIMIT 8
                    """,
                    (member_id, member_id),
                )
                prof["collaborators"] = [dict(r) for r in cur.fetchall()]
                return prof

    def toggle_follow(self, *, user_id: str, target_member_id: int, follow: bool) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, interests, department, name FROM university_members WHERE id = %s", (target_member_id,))
                target = cur.fetchone()
                if not target:
                    raise LookupError(f"Researcher #{target_member_id} not found.")
                follower_member_id = self._get_or_create_member_id(cur, user_id)
                if follower_member_id == target_member_id:
                    raise ValueError("You cannot follow yourself.")

                weights = self._load_weights(cur, user_id)
                w = float(weights.get("weight_follow", 3.0))
                matches = match_interest_slugs_for_text(
                    body=" ".join(str(x) for x in (target.get("interests") or [])),
                    department=str(target.get("department") or ""),
                )
                cur.execute("SELECT id, slug FROM interests")
                slug_map = {str(r["slug"]): int(r["id"]) for r in cur.fetchall()}
                interest_ids = [slug_map[slug] for slug, _ in matches if slug in slug_map]

                if follow:
                    cur.execute(
                        "INSERT INTO member_follows (follower_id, followee_id, created_at) VALUES (%s, %s, NOW()) ON CONFLICT DO NOTHING RETURNING followee_id",
                        (follower_member_id, target_member_id),
                    )
                    if cur.fetchone():
                        cur.execute(
                            "INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight) VALUES (%s, 'follow', 'researcher', %s, %s, %s)",
                            (user_id, str(target_member_id), Jsonb({"name": target["name"]}), w),
                        )
                        self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=interest_ids, delta=w)
                else:
                    cur.execute(
                        "DELETE FROM member_follows WHERE follower_id = %s AND followee_id = %s RETURNING followee_id",
                        (follower_member_id, target_member_id),
                    )
                    if cur.fetchone():
                        cur.execute(
                            "INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight) VALUES (%s, 'unfollow', 'researcher', %s, %s, %s)",
                            (user_id, str(target_member_id), Jsonb({"name": target["name"]}), -w),
                        )
                        self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=interest_ids, delta=-w)

                cur.execute("SELECT COUNT(*) AS cnt FROM member_follows WHERE followee_id = %s", (target_member_id,))
                followers = int(cur.fetchone()["cnt"])
            conn.commit()
        return {"member_id": target_member_id, "following": follow, "followers_count": followers}

    # ── Documents, Pages, Status & Access Control ─────────────────────────────

    def list_documents_scoped(
        self,
        *,
        user_id: str | None,
        query: str | None = None,
        scope: str = "all",
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        where = ["1=1"]
        params: list[Any] = []
        sc = (scope or "all").strip().lower()

        if sc == "mine":
            if not user_id:
                return []
            where.append("p.owner_user_id = %s")
            params.append(user_id)
        elif sc == "shared":
            if not user_id:
                return []
            where.append(
                "(p.owner_user_id IS DISTINCT FROM %s AND EXISTS (SELECT 1 FROM document_access da WHERE da.paper_id = p.id AND da.user_id = %s))"
            )
            params.extend([user_id, user_id])
        elif sc == "library":
            where.append("p.visibility = 'public'")
        else:
            where.append(
                "(p.visibility = 'public' OR (CAST(%s AS TEXT) IS NOT NULL AND p.owner_user_id = CAST(%s AS TEXT)) "
                "OR (CAST(%s AS TEXT) IS NOT NULL AND EXISTS (SELECT 1 FROM document_access da WHERE da.paper_id = p.id AND da.user_id = CAST(%s AS TEXT))))"
            )
            params.extend([user_id, user_id, user_id, user_id])

        if query and query.strip():
            like_q = f"%{query.strip().lower()}%"
            where.append("(LOWER(p.title) LIKE %s OR LOWER(COALESCE(p.abstract, '')) LIKE %s OR LOWER(p.authors::text) LIKE %s)")
            params.extend([like_q, like_q, like_q])

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT
                        p.id, p.source, p.title, p.authors, p.abstract, p.doi, p.arxiv_id,
                        p.openalex_id, p.published_year, p.page_count, p.pdf_path, p.source_url,
                        p.owner_user_id, p.visibility, p.processing_status, p.processing_error,
                        p.file_size_bytes, p.ocr_pages, p.sections, p.created_at,
                        COUNT(DISTINCT ps.id) AS passage_count,
                        GREATEST(
                            (SELECT COUNT(DISTINCT ls.member_id) FROM library_saves ls WHERE ls.paper_id = p.id),
                            (SELECT COUNT(DISTINCT usi.user_id)
                             FROM user_saved_items usi
                             INNER JOIN university_library_items uli ON uli.id = usi.library_item_id
                             WHERE uli.paper_id = p.id)
                        ) AS save_count,
                        COALESCE(pgm.pagerank, 0.0) AS pagerank,
                        COALESCE(pgm.in_degree, 0) AS citation_in_degree
                    FROM papers p
                    LEFT JOIN passages ps ON ps.paper_id = p.id
                    LEFT JOIN paper_graph_metrics pgm ON pgm.paper_id = p.id
                    WHERE {' AND '.join(where)}
                    GROUP BY p.id, pgm.pagerank, pgm.in_degree
                    ORDER BY
                        CASE WHEN CAST(%s AS TEXT) IS NOT NULL AND p.owner_user_id = CAST(%s AS TEXT) THEN 0 ELSE 1 END,
                        p.created_at DESC, p.id DESC
                    LIMIT %s OFFSET %s
                    """,
                    (*params, user_id, user_id, limit, offset),
                )
                rows = list(cur.fetchall())
                saved_paper_ids: set[int] = set()
                if user_id and rows:
                    pids = [int(r["id"]) for r in rows]
                    cur.execute(
                        """
                        SELECT DISTINCT uli.paper_id
                        FROM user_saved_items usi
                        INNER JOIN university_library_items uli ON uli.id = usi.library_item_id
                        WHERE usi.user_id = %s AND uli.paper_id = ANY(%s)
                        """,
                        (user_id, pids),
                    )
                    saved_paper_ids = {int(r["paper_id"]) for r in cur.fetchall() if r.get("paper_id")}
                for item in rows:
                    is_owner = bool(user_id and item.get("owner_user_id") == user_id)
                    item["is_owner"] = is_owner
                    item["can_edit"] = is_owner
                    item["can_delete"] = is_owner
                    item["user_saved"] = int(item["id"]) in saved_paper_ids
                    item["pagerank"] = round(float(item.get("pagerank") or 0.0), 6)
                return rows

    def get_document_detail(self, paper_id: int, *, user_id: str | None) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        p.id, p.source, p.title, p.authors, p.abstract, p.doi, p.arxiv_id,
                        p.openalex_id, p.published_year, p.page_count, p.pdf_path, p.source_url,
                        p.owner_user_id, p.visibility, p.processing_status, p.processing_error,
                        p.file_size_bytes, p.ocr_pages, p.sections, p.created_at, p.updated_at,
                        (SELECT COUNT(*) FROM passages ps WHERE ps.paper_id = p.id) AS passage_count,
                        GREATEST(
                            (SELECT COUNT(DISTINCT ls.member_id) FROM library_saves ls WHERE ls.paper_id = p.id),
                            (SELECT COUNT(DISTINCT usi.user_id)
                             FROM user_saved_items usi
                             INNER JOIN university_library_items uli ON uli.id = usi.library_item_id
                             WHERE uli.paper_id = p.id)
                        ) AS save_count,
                        COALESCE((SELECT pagerank FROM paper_graph_metrics WHERE paper_id = p.id LIMIT 1), 0.0) AS pagerank,
                        COALESCE((SELECT in_degree FROM paper_graph_metrics WHERE paper_id = p.id LIMIT 1), 0) AS citation_in_degree
                    FROM papers p
                    WHERE p.id = %s
                    """,
                    (paper_id,),
                )
                doc = cur.fetchone()
                if not doc:
                    return None
                if not self.store.user_can_access_document(paper_id, user_id):
                    raise PermissionError("You do not have permission to view this document.")

                cur.execute(
                    """
                    SELECT page_number, char_count, is_scanned, ocr_applied
                    FROM document_pages
                    WHERE paper_id = %s
                    ORDER BY page_number ASC
                    """,
                    (paper_id,),
                )
                pages_meta = list(cur.fetchall())
                if not pages_meta and Path(str(doc["pdf_path"])).is_file():
                    pages_meta = self._lazy_cache_pages(cur, paper_id, Path(str(doc["pdf_path"])))
                    conn.commit()

                cur.execute(
                    """
                    SELECT da.user_id, da.access_level, u.email, u.full_name
                    FROM document_access da
                    INNER JOIN user_profiles u ON u.user_id = da.user_id
                    WHERE da.paper_id = %s
                    """,
                    (paper_id,),
                )
                shared_with = list(cur.fetchall())

                user_saved_item = None
                if user_id:
                    cur.execute(
                        """
                        SELECT usi.id AS saved_item_id, usi.private_notes
                        FROM user_saved_items usi
                        INNER JOIN university_library_items uli ON uli.id = usi.library_item_id
                        WHERE usi.user_id = %s AND uli.paper_id = %s
                        LIMIT 1
                        """,
                        (user_id, paper_id),
                    )
                    user_saved_item = cur.fetchone()

        item = dict(doc)
        item["pages"] = pages_meta
        item["shared_with"] = shared_with
        item["can_edit"] = bool(user_id and item.get("owner_user_id") == user_id)
        item["pagerank"] = round(float(item.get("pagerank") or 0.0), 6)
        item["user_saved"] = user_saved_item is not None
        item["user_saved_item_id"] = int(user_saved_item["saved_item_id"]) if user_saved_item else None
        return item

    def _lazy_cache_pages(self, cur, paper_id: int, pdf_path: Path) -> list[dict[str, Any]]:
        extracted = extract_pdf(pdf_path, ocr_enabled=False)
        if extracted.pages:
            cur.executemany(
                """
                INSERT INTO document_pages (paper_id, page_number, text, char_count, is_scanned, ocr_applied)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (paper_id, page_number) DO NOTHING
                """,
                [
                    (paper_id, p.page_number, p.text.replace("\x00", ""), len(p.text), p.is_scanned, p.ocr_applied)
                    for p in extracted.pages
                ],
            )
        return [
            {
                "page_number": p.page_number,
                "char_count": len(p.text),
                "is_scanned": p.is_scanned,
                "ocr_applied": p.ocr_applied,
            }
            for p in extracted.pages
        ]

    def get_document_page_text(
        self,
        paper_id: int,
        page_number: int,
        *,
        user_id: str | None,
    ) -> dict[str, Any] | None:
        if not self.store.user_can_access_document(paper_id, user_id):
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1 FROM papers WHERE id = %s", (paper_id,))
                    if cur.fetchone():
                        raise PermissionError("You do not have permission to access this document.")
            return None

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT page_number, text, char_count, is_scanned, ocr_applied FROM document_pages WHERE paper_id = %s AND page_number = %s",
                    (paper_id, page_number),
                )
                row = cur.fetchone()
                if row:
                    return dict(row)
                cur.execute("SELECT pdf_path FROM papers WHERE id = %s", (paper_id,))
                p = cur.fetchone()
                if p and Path(str(p["pdf_path"])).is_file():
                    self._lazy_cache_pages(cur, paper_id, Path(str(p["pdf_path"])))
                    conn.commit()
                    cur.execute(
                        "SELECT page_number, text, char_count, is_scanned, ocr_applied FROM document_pages WHERE paper_id = %s AND page_number = %s",
                        (paper_id, page_number),
                    )
                    row2 = cur.fetchone()
                    return dict(row2) if row2 else None
        return None

    def share_document(
        self,
        paper_id: int,
        *,
        owner_user_id: str,
        target_email: str,
        access_level: str = "read",
    ) -> dict[str, Any]:
        clean_email = target_email.strip().lower()
        lvl = access_level if access_level in {"read", "write"} else "read"
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, owner_user_id, visibility FROM papers WHERE id = %s", (paper_id,))
                doc = cur.fetchone()
                if not doc:
                    raise LookupError(f"Document #{paper_id} not found.")
                if doc.get("owner_user_id") != owner_user_id:
                    raise PermissionError("Only the document owner can share it.")
                cur.execute("SELECT user_id, email, full_name FROM user_profiles WHERE email = %s", (clean_email,))
                target_user = cur.fetchone()
                if not target_user:
                    raise LookupError(f"No registered user found with email {clean_email}.")
                cur.execute(
                    """
                    INSERT INTO document_access (paper_id, user_id, access_level, granted_by)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (paper_id, user_id) DO UPDATE SET access_level = EXCLUDED.access_level
                    """,
                    (paper_id, str(target_user["user_id"]), lvl, owner_user_id),
                )
                if doc["visibility"] == "private":
                    cur.execute("UPDATE papers SET visibility = 'shared', updated_at = NOW() WHERE id = %s", (paper_id,))
            conn.commit()
        return {
            "paper_id": paper_id,
            "shared_with_email": str(target_user["email"]),
            "shared_with_name": str(target_user["full_name"]),
            "access_level": lvl,
        }

    def record_failed_document(
        self,
        *,
        sha256: str,
        title: str,
        pdf_path: Path,
        owner_user_id: str | None,
        visibility: str,
        error_message: str,
        file_size_bytes: int | None,
    ) -> int:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO papers (
                        sha256, source, title, pdf_path, owner_user_id, visibility,
                        processing_status, processing_error, file_size_bytes
                    )
                    VALUES (%s, 'local', %s, %s, %s, %s, 'failed', %s, %s)
                    ON CONFLICT (sha256) DO UPDATE SET
                        processing_status = 'failed',
                        processing_error = EXCLUDED.processing_error,
                        updated_at = NOW()
                    RETURNING id
                    """,
                    (
                        sha256,
                        title,
                        str(pdf_path.as_posix()),
                        owner_user_id,
                        visibility,
                        error_message[:1000],
                        file_size_bytes,
                    ),
                )
                pid = int(cur.fetchone()["id"])
                if owner_user_id:
                    cur.execute(
                        "INSERT INTO document_access (paper_id, user_id, access_level, granted_by) VALUES (%s, %s, 'owner', %s) ON CONFLICT DO NOTHING",
                        (pid, owner_user_id, owner_user_id),
                    )
            conn.commit()
        return pid

    def delete_document_scoped(self, paper_id: int, *, user_id: str | None) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, title, source, pdf_path, owner_user_id, visibility FROM papers WHERE id = %s", (paper_id,))
                doc = cur.fetchone()
                if not doc:
                    return None
                owner = doc.get("owner_user_id")
                if owner is not None:
                    if not user_id or owner != user_id:
                        raise PermissionError("Only the owner can delete this uploaded document.")
                cur.execute("DELETE FROM papers WHERE id = %s RETURNING id, title, source, pdf_path", (paper_id,))
                deleted = cur.fetchone()
            conn.commit()
            return dict(deleted) if deleted else None

    # ── F1: Topic Follows ─────────────────────────────────────────────────────

    def list_followed_topics(self, user_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT topic, created_at
                    FROM user_followed_topics
                    WHERE user_id = %s
                    ORDER BY created_at DESC, topic ASC
                    """,
                    (user_id,),
                )
                return [dict(r) for r in cur.fetchall()]

    def toggle_follow_topic(self, *, user_id: str, topic: str, follow: bool) -> dict[str, Any]:
        clean_topic = re.sub(r"\s+", " ", topic.strip().lower())
        if len(clean_topic) < 2:
            raise ValueError("Topic must be at least 2 characters.")

        with self._connect() as conn:
            with conn.cursor() as cur:
                weights = self._load_weights(cur, user_id)
                w = float(weights.get("weight_follow", 3.0))
                matches = match_interest_slugs_for_text(title=clean_topic, tags=[clean_topic])
                cur.execute("SELECT id, slug FROM interests")
                slug_map = {str(r["slug"]): int(r["id"]) for r in cur.fetchall()}
                interest_ids = [slug_map[slug] for slug, _ in matches if slug in slug_map]

                if follow:
                    cur.execute(
                        """
                        INSERT INTO user_followed_topics (user_id, topic, created_at)
                        VALUES (%s, %s, NOW())
                        ON CONFLICT (user_id, topic) DO NOTHING
                        RETURNING topic
                        """,
                        (user_id, clean_topic),
                    )
                    if cur.fetchone():
                        cur.execute(
                            "INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight) VALUES (%s, 'follow', 'topic', %s, %s, %s)",
                            (user_id, clean_topic, Jsonb({"topic": clean_topic}), w),
                        )
                        if interest_ids:
                            self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=interest_ids, delta=w)
                else:
                    cur.execute(
                        "DELETE FROM user_followed_topics WHERE user_id = %s AND topic = %s RETURNING topic",
                        (user_id, clean_topic),
                    )
                    if cur.fetchone():
                        cur.execute(
                            "INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight) VALUES (%s, 'unfollow', 'topic', %s, %s, %s)",
                            (user_id, clean_topic, Jsonb({"topic": clean_topic}), -w),
                        )
                        if interest_ids:
                            self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=interest_ids, delta=-w)

                cur.execute(
                    "SELECT topic, created_at FROM user_followed_topics WHERE user_id = %s ORDER BY created_at DESC, topic ASC",
                    (user_id,),
                )
                topics = [dict(r) for r in cur.fetchall()]
            conn.commit()
        return {"topic": clean_topic, "following": follow, "followed_topics": topics}

    # ── F3: Research Library, Personal Collections, Private Notes & Shared Catalog ──

    @staticmethod
    def _normalize_library_canonical_key(
        *,
        paper_id: int | None,
        doi: str | None,
        arxiv_id: str | None,
        openalex_id: str | None,
        source_url: str | None,
        title: str,
    ) -> str:
        if doi and doi.strip():
            d = doi.strip().lower().removeprefix("https://doi.org/").removeprefix("http://doi.org/")
            return f"doi:{d}"
        if arxiv_id and arxiv_id.strip():
            a = arxiv_id.strip().lower().removeprefix("https://arxiv.org/abs/").removesuffix(".pdf")
            return f"arxiv:{a}"
        if paper_id is not None:
            return f"paper:{int(paper_id)}"
        if openalex_id and openalex_id.strip():
            return f"oa:{openalex_id.strip()}"
        if source_url and source_url.strip():
            digest = hashlib.sha1(source_url.strip().lower().encode("utf-8")).hexdigest()[:16]
            return f"url:{digest}"
        norm_title = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()
        digest = hashlib.sha1(norm_title.encode("utf-8")).hexdigest()[:16]
        return f"title:{digest}"

    def sync_public_papers_to_shared_library(self) -> int:
        """Ensure every public paper has an entry in `university_library_items` for F3 shared browsing."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT p.id, p.source, p.title, p.authors, p.abstract, p.doi, p.arxiv_id,
                           p.openalex_id, p.published_year, p.source_url, p.pdf_path
                    FROM papers p
                    WHERE p.visibility = 'public'
                      AND NOT EXISTS (
                          SELECT 1 FROM university_library_items uli WHERE uli.paper_id = p.id
                      )
                    """
                )
                rows = list(cur.fetchall())
                inserted = 0
                for r in rows:
                    pid = int(r["id"])
                    pdf_path = str(r.get("pdf_path") or "")
                    dept = None
                    if "data/library/" in pdf_path:
                        parts = pdf_path.split("data/library/", 1)[1].split("/")
                        if parts and parts[0]:
                            dept = parts[0].upper()
                    ckey = self._normalize_library_canonical_key(
                        paper_id=pid,
                        doi=r.get("doi"),
                        arxiv_id=r.get("arxiv_id"),
                        openalex_id=r.get("openalex_id"),
                        source_url=r.get("source_url"),
                        title=str(r.get("title") or f"Paper #{pid}"),
                    )
                    cur.execute(
                        """
                        INSERT INTO university_library_items (
                            canonical_key, item_type, paper_id, title, authors, abstract,
                            source, source_url, doi, arxiv_id, openalex_id, department, published_year
                        )
                        VALUES (%s, 'paper', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (canonical_key) DO UPDATE SET
                            paper_id = COALESCE(university_library_items.paper_id, EXCLUDED.paper_id),
                            updated_at = NOW()
                        """,
                        (
                            ckey,
                            pid,
                            str(r.get("title") or f"Paper #{pid}"),
                            Jsonb(list(r.get("authors") or [])),
                            r.get("abstract"),
                            str(r.get("source") or "university_library"),
                            r.get("source_url"),
                            r.get("doi"),
                            r.get("arxiv_id"),
                            r.get("openalex_id"),
                            dept,
                            r.get("published_year"),
                        ),
                    )
                    inserted += 1
            conn.commit()
        return inserted

    def list_user_collections(self, user_id: str) -> list[dict[str, Any]]:
        """List only the authenticated user's private collections (strict ACL isolation)."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT c.id, c.user_id, c.name, c.description, c.created_at, c.updated_at,
                           COUNT(ci.saved_item_id) AS item_count
                    FROM library_collections c
                    LEFT JOIN collection_items ci ON ci.collection_id = c.id
                    WHERE c.user_id = %s
                    GROUP BY c.id
                    ORDER BY c.updated_at DESC, c.id ASC
                    """,
                    (user_id,),
                )
                return [dict(r) for r in cur.fetchall()]

    def create_collection(self, *, user_id: str, name: str, description: str | None = None) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Collection name is required.")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO library_collections (user_id, name, description, created_at, updated_at)
                    VALUES (%s, %s, %s, NOW(), NOW())
                    ON CONFLICT (user_id, name) DO UPDATE SET
                        description = COALESCE(EXCLUDED.description, library_collections.description),
                        updated_at = NOW()
                    RETURNING id, user_id, name, description, created_at, updated_at
                    """,
                    (user_id, clean_name, description.strip() if description else None),
                )
                row = dict(cur.fetchone())
                cur.execute(
                    "SELECT COUNT(*) AS cnt FROM collection_items WHERE collection_id = %s",
                    (int(row["id"]),),
                )
                row["item_count"] = int(cur.fetchone()["cnt"])
            conn.commit()
        return row

    def rename_collection(
        self,
        *,
        user_id: str,
        collection_id: int,
        name: str | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, user_id, name, description FROM library_collections WHERE id = %s", (collection_id,))
                col = cur.fetchone()
                if not col:
                    raise LookupError(f"Collection #{collection_id} not found.")
                if col["user_id"] != user_id:
                    raise PermissionError("You can only modify your own collections.")
                new_name = (name.strip() if name and name.strip() else str(col["name"]))
                new_desc = col.get("description") if description is None else (description.strip() or None)
                cur.execute(
                    """
                    UPDATE library_collections
                    SET name = %s, description = %s, updated_at = NOW()
                    WHERE id = %s
                    RETURNING id, user_id, name, description, created_at, updated_at
                    """,
                    (new_name, new_desc, collection_id),
                )
                row = dict(cur.fetchone())
                cur.execute(
                    "SELECT COUNT(*) AS cnt FROM collection_items WHERE collection_id = %s",
                    (collection_id,),
                )
                row["item_count"] = int(cur.fetchone()["cnt"])
            conn.commit()
        return row

    def delete_collection(self, *, user_id: str, collection_id: int) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, user_id FROM library_collections WHERE id = %s", (collection_id,))
                col = cur.fetchone()
                if not col:
                    return False
                if col["user_id"] != user_id:
                    raise PermissionError("You can only delete your own collections.")
                cur.execute("DELETE FROM library_collections WHERE id = %s", (collection_id,))
            conn.commit()
        return True

    def save_library_item(
        self,
        *,
        user_id: str,
        item_type: str = "paper",
        paper_id: int | None = None,
        title: str | None = None,
        authors: list[str] | None = None,
        abstract: str | None = None,
        source: str | None = None,
        source_url: str | None = None,
        doi: str | None = None,
        arxiv_id: str | None = None,
        openalex_id: str | None = None,
        department: str | None = None,
        published_year: int | None = None,
        metadata: dict[str, Any] | None = None,
        private_notes: str = "",
        collection_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        clean_type = item_type if item_type in {"paper", "article", "url", "doi", "arxiv"} else "paper"
        clean_doi = doi.strip().lower().removeprefix("https://doi.org/").removeprefix("http://doi.org/") if doi and doi.strip() else None
        clean_arxiv = arxiv_id.strip().removeprefix("https://arxiv.org/abs/").removesuffix(".pdf") if arxiv_id and arxiv_id.strip() else None
        clean_oa = openalex_id.strip() if openalex_id and openalex_id.strip() else None
        clean_url = source_url.strip() if source_url and source_url.strip() else None
        clean_title = title.strip() if title and title.strip() else ""
        clean_authors = list(authors or [])
        clean_abstract = abstract.strip() if abstract and abstract.strip() else None
        clean_source = (source or clean_type or "university_library").strip()
        clean_dept = department.strip().upper() if department and department.strip() else None
        clean_year = published_year
        resolved_paper_id: int | None = paper_id

        with self._connect() as conn:
            with conn.cursor() as cur:
                if resolved_paper_id is not None:
                    if not self.store.user_can_access_document(int(resolved_paper_id), user_id):
                        raise PermissionError("You do not have access to save this private document.")
                    cur.execute(
                        """
                        SELECT id, title, authors, abstract, source, source_url, doi, arxiv_id,
                               openalex_id, published_year, visibility
                        FROM papers
                        WHERE id = %s
                        """,
                        (int(resolved_paper_id),),
                    )
                    prow = cur.fetchone()
                    if not prow:
                        raise LookupError(f"Paper #{resolved_paper_id} not found.")
                    clean_title = clean_title or str(prow["title"])
                    clean_authors = clean_authors or list(prow.get("authors") or [])
                    clean_abstract = clean_abstract or prow.get("abstract")
                    clean_source = str(prow.get("source") or clean_source)
                    clean_url = clean_url or prow.get("source_url")
                    clean_doi = clean_doi or prow.get("doi")
                    clean_arxiv = clean_arxiv or prow.get("arxiv_id")
                    clean_oa = clean_oa or prow.get("openalex_id")
                    clean_year = clean_year or prow.get("published_year")
                else:
                    if clean_doi:
                        cur.execute("SELECT id FROM papers WHERE LOWER(doi) = %s AND visibility = 'public' LIMIT 1", (clean_doi,))
                        m = cur.fetchone()
                        if m:
                            resolved_paper_id = int(m["id"])
                    if resolved_paper_id is None and clean_arxiv:
                        cur.execute("SELECT id FROM papers WHERE LOWER(arxiv_id) = %s AND visibility = 'public' LIMIT 1", (clean_arxiv.lower(),))
                        m = cur.fetchone()
                        if m:
                            resolved_paper_id = int(m["id"])

                if not clean_title:
                    if clean_doi:
                        clean_title = f"DOI Record: {clean_doi}"
                    elif clean_arxiv:
                        clean_title = f"arXiv Paper: {clean_arxiv}"
                    elif clean_url:
                        clean_title = clean_url[:180]
                    else:
                        raise ValueError("Provide a title, paper_id, DOI, arXiv ID, or external URL.")

                if clean_arxiv and not clean_url:
                    clean_url = f"https://arxiv.org/abs/{clean_arxiv}"
                if clean_doi and not clean_url:
                    clean_url = f"https://doi.org/{clean_doi}"

                ckey = self._normalize_library_canonical_key(
                    paper_id=resolved_paper_id,
                    doi=clean_doi,
                    arxiv_id=clean_arxiv,
                    openalex_id=clean_oa,
                    source_url=clean_url,
                    title=clean_title,
                )

                cur.execute(
                    """
                    INSERT INTO university_library_items (
                        canonical_key, item_type, paper_id, title, authors, abstract,
                        source, source_url, doi, arxiv_id, openalex_id, department,
                        published_year, metadata, created_by_user_id, created_at, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW())
                    ON CONFLICT (canonical_key) DO UPDATE SET
                        paper_id = COALESCE(university_library_items.paper_id, EXCLUDED.paper_id),
                        source_url = COALESCE(university_library_items.source_url, EXCLUDED.source_url),
                        doi = COALESCE(university_library_items.doi, EXCLUDED.doi),
                        arxiv_id = COALESCE(university_library_items.arxiv_id, EXCLUDED.arxiv_id),
                        openalex_id = COALESCE(university_library_items.openalex_id, EXCLUDED.openalex_id),
                        abstract = COALESCE(university_library_items.abstract, EXCLUDED.abstract),
                        updated_at = NOW()
                    RETURNING id
                    """,
                    (
                        ckey,
                        clean_type,
                        resolved_paper_id,
                        clean_title,
                        Jsonb(clean_authors),
                        clean_abstract,
                        clean_source,
                        clean_url,
                        clean_doi,
                        clean_arxiv,
                        clean_oa,
                        clean_dept,
                        clean_year,
                        Jsonb(metadata or {}),
                        user_id,
                    ),
                )
                lib_item_id = int(cur.fetchone()["id"])
                member_id = self._get_or_create_member_id(cur, user_id)

                cur.execute(
                    """
                    INSERT INTO user_saved_items (user_id, library_item_id, member_id, private_notes, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, NOW(), NOW())
                    ON CONFLICT (user_id, library_item_id) DO UPDATE SET
                        private_notes = CASE
                            WHEN EXCLUDED.private_notes != '' THEN EXCLUDED.private_notes
                            ELSE user_saved_items.private_notes
                        END,
                        member_id = COALESCE(user_saved_items.member_id, EXCLUDED.member_id),
                        updated_at = NOW()
                    RETURNING id
                    """,
                    (user_id, lib_item_id, member_id, private_notes.strip()),
                )
                saved_item_id = int(cur.fetchone()["id"])

                if collection_ids:
                    clean_cids = list({int(cid) for cid in collection_ids})
                    cur.execute(
                        "SELECT id FROM library_collections WHERE user_id = %s AND id = ANY(%s)",
                        (user_id, clean_cids),
                    )
                    owned_cids = [int(r["id"]) for r in cur.fetchall()]
                    if owned_cids:
                        cur.executemany(
                            "INSERT INTO collection_items (collection_id, saved_item_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                            [(cid, saved_item_id) for cid in owned_cids],
                        )

                if resolved_paper_id is not None:
                    cur.execute("SELECT sha256 FROM papers WHERE id = %s", (resolved_paper_id,))
                    sha_row = cur.fetchone()
                    resolved_sha = str(sha_row["sha256"]) if sha_row and sha_row.get("sha256") else f"paper_{resolved_paper_id}"
                    cur.execute(
                        "SELECT 1 FROM library_saves WHERE member_id = %s AND paper_id = %s LIMIT 1",
                        (member_id, resolved_paper_id),
                    )
                    if not cur.fetchone():
                        cur.execute(
                            """
                            INSERT INTO library_saves (id, member_id, paper_id, paper_sha256, collection_name, private_note, created_at)
                            VALUES (
                                (SELECT COALESCE(MAX(id), 0) + 1 FROM library_saves),
                                %s, %s, %s, %s, NULL, NOW()
                            )
                            """,
                            (member_id, resolved_paper_id, resolved_sha, "Personal Library"),
                        )
                    cur.execute(
                        """
                        INSERT INTO activity_events (id, member_id, event_type, paper_id, paper_sha256, query_text, topic, created_at)
                        VALUES (
                            (SELECT COALESCE(MAX(id), 0) + 1 FROM activity_events),
                            %s, 'save', %s, %s, NULL, %s, NOW()
                        )
                        """,
                        (member_id, resolved_paper_id, resolved_sha, clean_dept or "general"),
                    )

                weights = self._load_weights(cur, user_id)
                w = float(weights.get("weight_save", 5.0))
                cur.execute(
                    "INSERT INTO user_activity (user_id, action_type, target_type, target_id, metadata, weight) VALUES (%s, 'save', 'library_item', %s, %s, %s)",
                    (user_id, str(lib_item_id), Jsonb({"title": clean_title, "paper_id": resolved_paper_id}), w),
                )
                matches = match_interest_slugs_for_text(title=clean_title, body=clean_abstract or "", tags=clean_authors)
                cur.execute("SELECT id, slug FROM interests")
                slug_map = {str(r["slug"]): int(r["id"]) for r in cur.fetchall()}
                iids = [slug_map[slug] for slug, _ in matches if slug in slug_map]
                if iids:
                    self._apply_behavioral_delta(cur, user_id=user_id, interest_ids=iids, delta=w)
            conn.commit()

        items = self.list_user_saved_items(user_id=user_id, limit=200)
        for it in items:
            if int(it["saved_item_id"]) == saved_item_id:
                return it
        raise RuntimeError("Saved item could not be reloaded.")

    def list_user_saved_items(
        self,
        *,
        user_id: str,
        collection_id: int | None = None,
        query: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List saved items, collections, and private notes strictly belonging to `user_id`."""
        where = ["usi.user_id = %s"]
        params: list[Any] = [user_id]
        if collection_id is not None:
            where.append(
                "EXISTS (SELECT 1 FROM collection_items ci INNER JOIN library_collections lc ON lc.id = ci.collection_id WHERE ci.saved_item_id = usi.id AND lc.id = %s AND lc.user_id = %s)"
            )
            params.extend([collection_id, user_id])
        if query and query.strip():
            like_q = f"%{query.strip().lower()}%"
            where.append("(LOWER(uli.title) LIKE %s OR LOWER(COALESCE(uli.abstract, '')) LIKE %s OR LOWER(usi.private_notes) LIKE %s)")
            params.extend([like_q, like_q, like_q])

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT
                        usi.id AS saved_item_id,
                        usi.library_item_id,
                        usi.private_notes,
                        usi.created_at AS saved_at,
                        usi.updated_at AS notes_updated_at,
                        uli.item_type,
                        uli.paper_id,
                        uli.title,
                        uli.authors,
                        uli.abstract,
                        uli.source,
                        uli.source_url,
                        uli.doi,
                        uli.arxiv_id,
                        uli.openalex_id,
                        uli.department,
                        uli.published_year,
                        uli.metadata,
                        (
                            SELECT COUNT(DISTINCT mkey)
                            FROM (
                                SELECT COALESCE('m:' || usi2.member_id::text, 'u:' || usi2.user_id) AS mkey
                                FROM user_saved_items usi2
                                WHERE usi2.library_item_id = uli.id
                                UNION
                                SELECT 'm:' || ls2.member_id::text AS mkey
                                FROM library_saves ls2
                                WHERE uli.paper_id IS NOT NULL AND ls2.paper_id = uli.paper_id
                            ) sub
                        ) AS shared_save_count
                    FROM user_saved_items usi
                    INNER JOIN university_library_items uli ON uli.id = usi.library_item_id
                    WHERE {' AND '.join(where)}
                    ORDER BY usi.updated_at DESC, usi.id DESC
                    LIMIT %s OFFSET %s
                    """,
                    (*params, limit, offset),
                )
                rows = [dict(r) for r in cur.fetchall()]
                if rows:
                    sids = [int(r["saved_item_id"]) for r in rows]
                    cur.execute(
                        """
                        SELECT ci.saved_item_id, lc.id AS collection_id, lc.name
                        FROM collection_items ci
                        INNER JOIN library_collections lc ON lc.id = ci.collection_id
                        WHERE lc.user_id = %s AND ci.saved_item_id = ANY(%s)
                        ORDER BY lc.name ASC
                        """,
                        (user_id, sids),
                    )
                    cols_map: dict[int, list[dict[str, Any]]] = {}
                    for cr in cur.fetchall():
                        cols_map.setdefault(int(cr["saved_item_id"]), []).append(
                            {"id": int(cr["collection_id"]), "name": str(cr["name"])}
                        )
                    for r in rows:
                        r["collections"] = cols_map.get(int(r["saved_item_id"]), [])
                return rows

    def update_saved_item_notes(
        self,
        *,
        user_id: str,
        saved_item_id: int,
        private_notes: str | None = None,
        collection_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, user_id, private_notes FROM user_saved_items WHERE id = %s", (saved_item_id,))
                row = cur.fetchone()
                if not row:
                    raise LookupError(f"Saved item #{saved_item_id} not found.")
                if row["user_id"] != user_id:
                    raise PermissionError("You cannot view or edit another user's saved item or notes.")
                if private_notes is not None:
                    cur.execute(
                        "UPDATE user_saved_items SET private_notes = %s, updated_at = NOW() WHERE id = %s",
                        (private_notes.strip(), saved_item_id),
                    )
                if collection_ids is not None:
                    cur.execute("DELETE FROM collection_items WHERE saved_item_id = %s", (saved_item_id,))
                    if collection_ids:
                        clean_cids = list({int(c) for c in collection_ids})
                        cur.execute(
                            "SELECT id FROM library_collections WHERE user_id = %s AND id = ANY(%s)",
                            (user_id, clean_cids),
                        )
                        owned = [int(r["id"]) for r in cur.fetchall()]
                        if owned:
                            cur.executemany(
                                "INSERT INTO collection_items (collection_id, saved_item_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                                [(cid, saved_item_id) for cid in owned],
                            )
            conn.commit()
        items = self.list_user_saved_items(user_id=user_id, limit=250)
        for it in items:
            if int(it["saved_item_id"]) == saved_item_id:
                return it
        raise LookupError(f"Saved item #{saved_item_id} not found.")

    def add_saved_item_to_collection(self, *, user_id: str, collection_id: int, saved_item_id: int) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT user_id FROM library_collections WHERE id = %s", (collection_id,))
                col = cur.fetchone()
                if not col:
                    raise LookupError(f"Collection #{collection_id} not found.")
                if col["user_id"] != user_id:
                    raise PermissionError("Collection belongs to another user.")
                cur.execute("SELECT user_id FROM user_saved_items WHERE id = %s", (saved_item_id,))
                si = cur.fetchone()
                if not si:
                    raise LookupError(f"Saved item #{saved_item_id} not found.")
                if si["user_id"] != user_id:
                    raise PermissionError("Saved item belongs to another user.")
                cur.execute(
                    "INSERT INTO collection_items (collection_id, saved_item_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (collection_id, saved_item_id),
                )
                cur.execute("UPDATE library_collections SET updated_at = NOW() WHERE id = %s", (collection_id,))
            conn.commit()
        return {"collection_id": collection_id, "saved_item_id": saved_item_id, "added": True}

    def remove_saved_item_from_collection(self, *, user_id: str, collection_id: int, saved_item_id: int) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT user_id FROM library_collections WHERE id = %s", (collection_id,))
                col = cur.fetchone()
                if not col:
                    raise LookupError(f"Collection #{collection_id} not found.")
                if col["user_id"] != user_id:
                    raise PermissionError("Collection belongs to another user.")
                cur.execute(
                    "DELETE FROM collection_items WHERE collection_id = %s AND saved_item_id = %s",
                    (collection_id, saved_item_id),
                )
            conn.commit()
        return {"collection_id": collection_id, "saved_item_id": saved_item_id, "removed": True}

    def delete_saved_item(self, *, user_id: str, saved_item_id: int) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, user_id, member_id, library_item_id FROM user_saved_items WHERE id = %s", (saved_item_id,))
                row = cur.fetchone()
                if not row:
                    return False
                if row["user_id"] != user_id:
                    raise PermissionError("You can only remove your own saved items.")
                cur.execute("SELECT paper_id FROM university_library_items WHERE id = %s", (int(row["library_item_id"]),))
                lib = cur.fetchone()
                cur.execute("DELETE FROM user_saved_items WHERE id = %s", (saved_item_id,))
                if lib and lib.get("paper_id") and row.get("member_id"):
                    cur.execute(
                        "DELETE FROM library_saves WHERE member_id = %s AND paper_id = %s",
                        (int(row["member_id"]), int(lib["paper_id"])),
                    )
            conn.commit()
        return True

    def list_shared_library_items(
        self,
        *,
        user_id: str | None,
        query: str | None = None,
        item_type: str | None = None,
        department: str | None = None,
        limit: int = 80,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List shared university library items with member save counts, source metadata, and ACL-safe collections."""
        self.sync_public_papers_to_shared_library()
        where = [
            """(
                uli.paper_id IS NULL
                OR p.visibility = 'public'
                OR (CAST(%s AS TEXT) IS NOT NULL AND p.owner_user_id = CAST(%s AS TEXT))
                OR (CAST(%s AS TEXT) IS NOT NULL AND EXISTS (
                    SELECT 1 FROM document_access da WHERE da.paper_id = uli.paper_id AND da.user_id = CAST(%s AS TEXT)
                ))
            )"""
        ]
        params: list[Any] = [user_id, user_id, user_id, user_id]
        if query and query.strip():
            like_q = f"%{query.strip().lower()}%"
            where.append("(LOWER(uli.title) LIKE %s OR LOWER(COALESCE(uli.abstract, '')) LIKE %s OR LOWER(uli.authors::text) LIKE %s)")
            params.extend([like_q, like_q, like_q])
        if item_type and item_type.strip():
            where.append("uli.item_type = %s")
            params.append(item_type.strip().lower())
        if department and department.strip():
            where.append("UPPER(COALESCE(uli.department, '')) = %s")
            params.append(department.strip().upper())

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT
                        uli.id, uli.item_type, uli.paper_id, uli.title, uli.authors, uli.abstract,
                        uli.source, uli.source_url, uli.doi, uli.arxiv_id, uli.openalex_id,
                        uli.department, uli.published_year, uli.metadata, uli.created_at,
                        (
                            SELECT COUNT(DISTINCT mkey)
                            FROM (
                                SELECT COALESCE('m:' || usi.member_id::text, 'u:' || usi.user_id) AS mkey
                                FROM user_saved_items usi
                                WHERE usi.library_item_id = uli.id
                                UNION
                                SELECT 'm:' || ls.member_id::text AS mkey
                                FROM library_saves ls
                                WHERE uli.paper_id IS NOT NULL AND ls.paper_id = uli.paper_id
                            ) sub
                        ) AS save_count
                    FROM university_library_items uli
                    LEFT JOIN papers p ON p.id = uli.paper_id
                    WHERE {' AND '.join(where)}
                    ORDER BY save_count DESC, uli.updated_at DESC, uli.id DESC
                    LIMIT %s OFFSET %s
                    """,
                    (*params, limit, offset),
                )
                rows = [dict(r) for r in cur.fetchall()]
                if user_id and rows:
                    lids = [int(r["id"]) for r in rows]
                    cur.execute(
                        "SELECT id, library_item_id FROM user_saved_items WHERE user_id = %s AND library_item_id = ANY(%s)",
                        (user_id, lids),
                    )
                    saved_map = {int(r["library_item_id"]): int(r["id"]) for r in cur.fetchall()}
                    cur.execute(
                        """
                        SELECT usi.library_item_id, lc.id AS collection_id, lc.name
                        FROM user_saved_items usi
                        INNER JOIN collection_items ci ON ci.saved_item_id = usi.id
                        INNER JOIN library_collections lc ON lc.id = ci.collection_id
                        WHERE usi.user_id = %s AND lc.user_id = %s AND usi.library_item_id = ANY(%s)
                        """,
                        (user_id, user_id, lids),
                    )
                    col_map: dict[int, list[dict[str, Any]]] = {}
                    for cr in cur.fetchall():
                        col_map.setdefault(int(cr["library_item_id"]), []).append(
                            {"id": int(cr["collection_id"]), "name": str(cr["name"])}
                        )
                    for r in rows:
                        lid = int(r["id"])
                        r["user_saved"] = lid in saved_map
                        r["user_saved_item_id"] = saved_map.get(lid)
                        r["related_collections"] = col_map.get(lid, [])
                else:
                    for r in rows:
                        r["user_saved"] = False
                        r["user_saved_item_id"] = None
                        r["related_collections"] = []
                return rows

    def list_rss_articles(self, *, query: str | None = None, department: str | None = None, limit: int = 40) -> list[dict[str, Any]]:
        where = ["1=1"]
        params: list[Any] = []
        if query and query.strip():
            like_q = f"%{query.strip().lower()}%"
            where.append("(LOWER(title) LIKE %s OR LOWER(summary) LIKE %s)")
            params.extend([like_q, like_q])
        if department and department.strip():
            where.append("UPPER(department) = %s")
            params.append(department.strip().upper())
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT article_id, feed_id, feed_name, category, department, title, url, summary, published_at, tags
                    FROM rss_articles
                    WHERE {' AND '.join(where)}
                    ORDER BY published_at DESC NULLS LAST, article_id ASC
                    LIMIT %s
                    """,
                    (*params, limit),
                )
                return [dict(r) for r in cur.fetchall()]
