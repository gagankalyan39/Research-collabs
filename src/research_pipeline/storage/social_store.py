"""PostgreSQL repository for profiles, publications, friends, DMs, groups, sharing & notifications."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import secrets
from typing import Any

from psycopg.types.json import Jsonb

from research_pipeline.auth import hash_password

DEFAULT_PRIVACY_SETTINGS: dict[str, Any] = {
    "show_email": False,
    "show_friends": True,
    "show_followers": True,
    "show_saved_papers": True,
    "allow_messages_from": "everyone",  # everyone | friends_only | nobody
    "allow_friend_requests": True,
}

ALLOWED_MESSAGE_CONTENT_TYPES = {
    "text",
    "paper",
    "external_paper",
    "post",
    "profile",
    "link",
    "document",
}
ALLOWED_SHARE_CONTENT_TYPES = {"paper", "external_paper", "post", "profile", "link", "document"}
ALLOWED_SHARE_TARGET_TYPES = {"friend", "conversation", "group", "group_discussion", "copy_link"}


def _clean_str_list(values: Any, *, max_items: int = 30) -> list[str]:
    if not values:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for raw in values:
        s = " ".join(str(raw or "").split()).strip()
        if not s:
            continue
        k = s.lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(s[:80])
        if len(out) >= max_items:
            break
    return out


def _merge_privacy(existing: Any, patch: dict[str, Any] | None = None) -> dict[str, Any]:
    merged = dict(DEFAULT_PRIVACY_SETTINGS)
    if isinstance(existing, dict):
        merged.update({k: existing[k] for k in merged if k in existing})
    if isinstance(patch, dict):
        for k in ("show_email", "show_friends", "show_followers", "show_saved_papers", "allow_friend_requests"):
            if k in patch and isinstance(patch[k], bool):
                merged[k] = patch[k]
        if "allow_messages_from" in patch:
            val = str(patch["allow_messages_from"]).strip().lower()
            if val in {"everyone", "friends_only", "nobody"}:
                merged["allow_messages_from"] = val
    return merged


def _pair_ids(u1: str, u2: str) -> tuple[str, str]:
    return (u1, u2) if u1 < u2 else (u2, u1)


def _direct_pair_key(u1: str, u2: str) -> str:
    low, high = _pair_ids(u1, u2)
    return f"{low}::{high}"


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-") or "research-group"
    return f"{base[:48]}-{secrets.token_hex(3)}"


class SocialRepository:
    """Domain-isolated PostgreSQL repository for social, search-save, DM, group & notification workflows."""

    def __init__(self, store: Any) -> None:
        self.store = store

    def _connect(self):
        return self.store._connect(with_vector=False)

    def ensure_schema(self) -> None:
        """Apply idempotent 0003 social and 0004 admin moderation DDL when not already present."""
        from importlib.util import module_from_spec, spec_from_file_location

        migrations = (
            ("0003_social_network_and_external_search.py", "SOCIAL_UPGRADE_SQL", "_mig_0003_social"),
            ("0004_admin_account_moderation.py", "ADMIN_MODERATION_UPGRADE_SQL", "_mig_0004_admin"),
            ("0005_admin_audit_and_monitoring.py", "ADMIN_AUDIT_UPGRADE_SQL", "_mig_0005_admin_audit"),
        )
        versions_dir = Path(__file__).resolve().parents[3] / "alembic" / "versions"
        with self._connect() as conn:
            with conn.cursor() as cur:
                for filename, attr, mod_name in migrations:
                    mig_path = versions_dir / filename
                    if not mig_path.is_file():
                        continue
                    spec = spec_from_file_location(mod_name, mig_path)
                    if spec and spec.loader:
                        mod = module_from_spec(spec)
                        spec.loader.exec_module(mod)
                        sql = getattr(mod, attr, "")
                        if sql:
                            cur.execute(sql)
            conn.commit()

    # ── Shared Internal Helpers ──────────────────────────────────────────────

    def _get_member_id_for_user(self, cur, user_id: str) -> int | None:
        cur.execute("SELECT id FROM university_members WHERE user_id = %s LIMIT 1", (user_id,))
        row = cur.fetchone()
        return int(row["id"]) if row else None

    def _ensure_member_row(self, cur, user_id: str) -> int:
        mid = self._get_member_id_for_user(cur, user_id)
        if mid is not None:
            return mid
        cur.execute(
            """
            SELECT user_id, email, full_name, role, department, bio, interests, homepage_url, publications_url
            FROM user_profiles WHERE user_id = %s
            """,
            (user_id,),
        )
        p = cur.fetchone()
        if not p:
            raise LookupError("User account not found.")
        return self.store._ensure_member_row(
            cur,
            user_id=user_id,
            email=str(p["email"]),
            full_name=str(p["full_name"]),
            role=str(p.get("role") or "student"),
            department=p.get("department"),
            bio=p.get("bio"),
            interests=list(p.get("interests") or []),
            homepage_url=p.get("homepage_url"),
            publications_url=p.get("publications_url"),
        )

    def _are_friends(self, cur, u1: str, u2: str) -> bool:
        if not u1 or not u2 or u1 == u2:
            return False
        low, high = _pair_ids(u1, u2)
        cur.execute("SELECT 1 FROM friendships WHERE user_low_id = %s AND user_high_id = %s", (low, high))
        return cur.fetchone() is not None

    def _block_state(self, cur, viewer_id: str, target_id: str) -> tuple[bool, bool]:
        """Return (viewer_blocked_target, target_blocked_viewer)."""
        cur.execute(
            """
            SELECT blocker_user_id, blocked_user_id
            FROM user_blocks
            WHERE (blocker_user_id = %s AND blocked_user_id = %s)
               OR (blocker_user_id = %s AND blocked_user_id = %s)
            """,
            (viewer_id, target_id, target_id, viewer_id),
        )
        rows = list(cur.fetchall())
        v_blocked_t = any(r["blocker_user_id"] == viewer_id for r in rows)
        t_blocked_v = any(r["blocker_user_id"] == target_id for r in rows)
        return v_blocked_t, t_blocked_v

    def _create_notification(
        self,
        cur,
        *,
        user_id: str,
        actor_user_id: str | None,
        notif_type: str,
        title: str,
        body: str = "",
        link_path: str | None = None,
        metadata: dict[str, Any] | None = None,
        dedup_key: str | None = None,
    ) -> dict[str, Any] | None:
        if actor_user_id and user_id == actor_user_id:
            return None
        if dedup_key:
            cur.execute(
                """
                INSERT INTO notifications
                    (user_id, actor_user_id, notif_type, title, body, link_path, metadata, dedup_key)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (user_id, dedup_key) WHERE dedup_key IS NOT NULL AND is_read = FALSE DO NOTHING
                RETURNING *
                """,
                (
                    user_id,
                    actor_user_id,
                    notif_type,
                    title[:200],
                    body[:500],
                    link_path,
                    Jsonb(metadata or {}),
                    dedup_key,
                ),
            )
        else:
            cur.execute(
                """
                INSERT INTO notifications
                    (user_id, actor_user_id, notif_type, title, body, link_path, metadata, dedup_key)
                VALUES (%s, %s, %s, %s, %s, %s, %s, NULL)
                RETURNING *
                """,
                (
                    user_id,
                    actor_user_id,
                    notif_type,
                    title[:200],
                    body[:500],
                    link_path,
                    Jsonb(metadata or {}),
                ),
            )
        row = cur.fetchone()
        return self._serialize_notification(row) if row else None

    @staticmethod
    def _serialize_notification(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "user_id": row["user_id"],
            "actor_user_id": row.get("actor_user_id"),
            "notif_type": row["notif_type"],
            "title": row["title"],
            "body": row.get("body") or "",
            "link_path": row.get("link_path"),
            "metadata": dict(row.get("metadata") or {}),
            "is_read": bool(row.get("is_read")),
            "read_at": row["read_at"].isoformat() if row.get("read_at") else None,
            "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        }

    def _user_summary(self, row: dict[str, Any], *, viewer_user_id: str | None = None) -> dict[str, Any]:
        uid = row.get("user_id")
        priv = _merge_privacy(row.get("privacy_settings"))
        is_self = bool(viewer_user_id and uid and viewer_user_id == uid)
        show_email = is_self or bool(priv.get("show_email"))
        return {
            "user_id": uid,
            "member_id": row.get("member_id"),
            "full_name": row.get("full_name") or row.get("name"),
            "email": row.get("email") if show_email else None,
            "email_visible": show_email,
            "role": row.get("role") or "student",
            "department": row.get("department") or "CSE",
            "batch_year": row.get("batch_year"),
            "avatar_url": row.get("avatar_url"),
            "bio": row.get("bio"),
            "interests": list(row.get("interests") or []),
            "skills": list(row.get("skills") or []),
            "topics": list(row.get("topics") or []),
        }

    # ── Feature 1: Profiles & Publications ────────────────────────────────────

    def get_full_profile(self, target_identifier: str, *, viewer_user_id: str | None = None) -> dict[str, Any] | None:
        clean_id = str(target_identifier).strip()
        if not clean_id:
            return None

        with self._connect() as conn:
            with conn.cursor() as cur:
                row: dict[str, Any] | None = None
                if clean_id == "me" and viewer_user_id:
                    clean_id = viewer_user_id

                cur.execute(
                    """
                    SELECT
                        u.user_id, u.email, u.full_name, u.university_id, u.role, u.department,
                        u.batch_year, u.bio, u.homepage_url, u.publications_url, u.interests,
                        u.avatar_url, u.skills, u.topics, u.privacy_settings, u.onboarding_completed,
                        u.created_at, u.updated_at, um.id AS member_id, um.joined_at
                    FROM user_profiles u
                    LEFT JOIN university_members um ON um.user_id = u.user_id
                    WHERE u.user_id = %s
                    LIMIT 1
                    """,
                    (clean_id,),
                )
                found = cur.fetchone()
                if found:
                    row = dict(found)
                elif clean_id.isdigit():
                    cur.execute(
                        """
                        SELECT
                            m.user_id, COALESCE(u.email, m.email) AS email,
                            COALESCE(u.full_name, m.name) AS full_name,
                            u.university_id, COALESCE(u.role, m.role) AS role,
                            COALESCE(u.department, m.department) AS department,
                            u.batch_year, COALESCE(u.bio, m.bio) AS bio,
                            COALESCE(u.homepage_url, m.homepage_url) AS homepage_url,
                            COALESCE(u.publications_url, m.publications_url) AS publications_url,
                            COALESCE(u.interests, m.interests) AS interests,
                            COALESCE(u.avatar_url, m.avatar_url) AS avatar_url,
                            COALESCE(u.skills, m.skills) AS skills,
                            COALESCE(u.topics, m.topics) AS topics,
                            COALESCE(u.privacy_settings, m.privacy_settings) AS privacy_settings,
                            COALESCE(u.onboarding_completed, TRUE) AS onboarding_completed,
                            COALESCE(u.created_at, m.joined_at) AS created_at,
                            u.updated_at, m.id AS member_id, m.joined_at
                        FROM university_members m
                        LEFT JOIN user_profiles u ON u.user_id = m.user_id
                        WHERE m.id = %s
                        LIMIT 1
                        """,
                        (int(clean_id),),
                    )
                    found = cur.fetchone()
                    if found:
                        row = dict(found)
                if not row:
                    return None

                target_uid: str | None = row.get("user_id")
                target_mid: int | None = int(row["member_id"]) if row.get("member_id") is not None else None
                priv = _merge_privacy(row.get("privacy_settings"))
                is_self = bool(viewer_user_id and target_uid and viewer_user_id == target_uid)

                # Block & friendship state
                is_friend = False
                friend_req_status = "none"
                friend_req_id: int | None = None
                blocked_by_viewer = False
                blocked_viewer = False
                if viewer_user_id and target_uid and not is_self:
                    blocked_by_viewer, blocked_viewer = self._block_state(cur, viewer_user_id, target_uid)
                    is_friend = self._are_friends(cur, viewer_user_id, target_uid)
                    if not is_friend:
                        cur.execute(
                            """
                            SELECT id, sender_user_id, receiver_user_id
                            FROM friend_requests
                            WHERE status = 'pending'
                              AND ((sender_user_id = %s AND receiver_user_id = %s)
                                OR (sender_user_id = %s AND receiver_user_id = %s))
                            ORDER BY id DESC
                            LIMIT 1
                            """,
                            (viewer_user_id, target_uid, target_uid, viewer_user_id),
                        )
                        fr = cur.fetchone()
                        if fr:
                            friend_req_id = int(fr["id"])
                            friend_req_status = (
                                "sent_pending" if fr["sender_user_id"] == viewer_user_id else "received_pending"
                            )

                # Follow state
                is_following = False
                followers_list: list[dict[str, Any]] = []
                following_list: list[dict[str, Any]] = []
                followers_count = 0
                following_count = 0
                if target_mid is not None:
                    cur.execute("SELECT COUNT(*) AS c FROM member_follows WHERE followee_id = %s", (target_mid,))
                    followers_count = int(cur.fetchone()["c"])
                    cur.execute("SELECT COUNT(*) AS c FROM member_follows WHERE follower_id = %s", (target_mid,))
                    following_count = int(cur.fetchone()["c"])
                    if viewer_user_id and not is_self:
                        vmid = self._get_member_id_for_user(cur, viewer_user_id)
                        if vmid is not None:
                            cur.execute(
                                "SELECT 1 FROM member_follows WHERE follower_id = %s AND followee_id = %s",
                                (vmid, target_mid),
                            )
                            is_following = cur.fetchone() is not None

                    if is_self or priv.get("show_followers", True):
                        cur.execute(
                            """
                            SELECT m.id AS member_id, m.user_id, m.name AS full_name, m.email, m.role,
                                   m.department, m.avatar_url, u.batch_year, u.privacy_settings
                            FROM member_follows mf
                            INNER JOIN university_members m ON m.id = mf.follower_id
                            LEFT JOIN user_profiles u ON u.user_id = m.user_id
                            WHERE mf.followee_id = %s
                            ORDER BY mf.created_at DESC
                            LIMIT 40
                            """,
                            (target_mid,),
                        )
                        followers_list = [self._user_summary(dict(r), viewer_user_id=viewer_user_id) for r in cur.fetchall()]
                        cur.execute(
                            """
                            SELECT m.id AS member_id, m.user_id, m.name AS full_name, m.email, m.role,
                                   m.department, m.avatar_url, u.batch_year, u.privacy_settings
                            FROM member_follows mf
                            INNER JOIN university_members m ON m.id = mf.followee_id
                            LEFT JOIN user_profiles u ON u.user_id = m.user_id
                            WHERE mf.follower_id = %s
                            ORDER BY mf.created_at DESC
                            LIMIT 40
                            """,
                            (target_mid,),
                        )
                        following_list = [self._user_summary(dict(r), viewer_user_id=viewer_user_id) for r in cur.fetchall()]

                # Friends & Mutual friends
                friends_list: list[dict[str, Any]] = []
                friends_count = 0
                mutual_friends: list[dict[str, Any]] = []
                if target_uid:
                    cur.execute(
                        "SELECT COUNT(*) AS c FROM friendships WHERE user_low_id = %s OR user_high_id = %s",
                        (target_uid, target_uid),
                    )
                    friends_count = int(cur.fetchone()["c"])
                    if (is_self or priv.get("show_friends", True)) and not blocked_viewer:
                        friends_list = self._list_friends_cur(cur, target_uid, viewer_user_id=viewer_user_id)
                    if viewer_user_id and not is_self and not blocked_viewer:
                        mutual_friends = self._list_mutual_friends_cur(cur, viewer_user_id, target_uid, viewer_user_id=viewer_user_id)

                # Publications
                publications: list[dict[str, Any]] = []
                if target_uid:
                    cur.execute(
                        """
                        SELECT id, user_id, title, authors, venue, published_year, doi, arxiv_id, url, paper_id, created_at
                        FROM user_publications
                        WHERE user_id = %s
                        ORDER BY published_year DESC NULLS LAST, id DESC
                        """,
                        (target_uid,),
                    )
                    for pub in cur.fetchall():
                        d = dict(pub)
                        if d.get("paper_id") and not self.store.user_can_access_document(int(d["paper_id"]), viewer_user_id):
                            d["paper_id"] = None
                        publications.append(d)

                # Followed topics (combine profile.topics + user_followed_topics)
                topics = list(row.get("topics") or [])
                if target_uid:
                    cur.execute("SELECT topic FROM user_followed_topics WHERE user_id = %s ORDER BY created_at DESC", (target_uid,))
                    topics = _clean_str_list([*topics, *[r["topic"] for r in cur.fetchall()]])

                # Public posts (with private paper ACL strip)
                recent_posts: list[dict[str, Any]] = []
                posts_count = 0
                if target_mid is not None:
                    cur.execute(
                        "SELECT COUNT(*) AS c FROM university_posts WHERE author_id = %s AND is_deleted = FALSE",
                        (target_mid,),
                    )
                    posts_count = int(cur.fetchone()["c"])
                    cur.execute(
                        """
                        SELECT p.id, p.title, p.body, p.department, p.tags, p.paper_id, p.link_url,
                               p.upvotes, p.share_count, p.created_at,
                               pa.title AS paper_title, pa.visibility AS paper_visibility, pa.owner_user_id AS paper_owner
                        FROM university_posts p
                        LEFT JOIN papers pa ON pa.id = p.paper_id
                        WHERE p.author_id = %s AND p.is_deleted = FALSE
                        ORDER BY p.created_at DESC
                        LIMIT 25
                        """,
                        (target_mid,),
                    )
                    for p in cur.fetchall():
                        pd = dict(p)
                        if pd.get("paper_id") and pd.get("paper_visibility") != "public":
                            if not viewer_user_id or not self.store.user_can_access_document(int(pd["paper_id"]), viewer_user_id):
                                pd["paper_id"] = None
                                pd["paper_title"] = None
                        recent_posts.append(pd)

                # Public / Saved Research Papers
                saved_papers: list[dict[str, Any]] = []
                if (is_self or priv.get("show_saved_papers", True)) and target_mid is not None:
                    cur.execute(
                        """
                        SELECT DISTINCT p.id, p.title, p.source, p.published_year, p.doi, p.arxiv_id
                        FROM library_saves ls
                        INNER JOIN papers p ON p.id = ls.paper_id
                        WHERE ls.member_id = %s AND p.visibility = 'public'
                        ORDER BY p.id DESC
                        LIMIT 15
                        """,
                        (target_mid,),
                    )
                    saved_papers = [dict(r) for r in cur.fetchall()]

                # Shared research interests with viewer
                shared_interests: list[str] = []
                target_terms = list(row.get("interests") or []) + topics + list(row.get("skills") or [])
                if viewer_user_id and not is_self:
                    cur.execute(
                        "SELECT interests, topics, skills FROM user_profiles WHERE user_id = %s",
                        (viewer_user_id,),
                    )
                    vp = cur.fetchone()
                    if vp:
                        v_terms = {
                            str(x).strip().lower()
                            for x in ([*(vp.get("interests") or []), *(vp.get("topics") or []), *(vp.get("skills") or [])])
                            if str(x).strip()
                        }
                        seen_sh: set[str] = set()
                        for t in target_terms:
                            tl = str(t).strip().lower()
                            if tl in v_terms and tl not in seen_sh:
                                seen_sh.add(tl)
                                shared_interests.append(str(t).strip())

                show_email = is_self or bool(priv.get("show_email"))
                return {
                    "user_id": target_uid,
                    "member_id": target_mid,
                    "email": row.get("email") if show_email else None,
                    "email_visible": show_email,
                    "full_name": row.get("full_name"),
                    "university_id": row.get("university_id") if (is_self or show_email) else row.get("university_id"),
                    "role": row.get("role") or "student",
                    "department": row.get("department") or "CSE",
                    "batch_year": row.get("batch_year"),
                    "avatar_url": row.get("avatar_url"),
                    "bio": row.get("bio"),
                    "homepage_url": row.get("homepage_url"),
                    "publications_url": row.get("publications_url"),
                    "interests": list(row.get("interests") or []),
                    "skills": list(row.get("skills") or []),
                    "topics": topics,
                    "privacy_settings": priv if is_self else {
                        "show_friends": priv.get("show_friends", True),
                        "show_followers": priv.get("show_followers", True),
                        "allow_friend_requests": priv.get("allow_friend_requests", True),
                        "allow_messages_from": priv.get("allow_messages_from", "everyone"),
                    },
                    "joined_at": row.get("joined_at") or row.get("created_at"),
                    "is_self": is_self,
                    "is_following": is_following,
                    "is_friend": is_friend,
                    "friend_request_status": friend_req_status,
                    "friend_request_id": friend_req_id,
                    "is_blocked_by_viewer": blocked_by_viewer,
                    "has_blocked_viewer": blocked_viewer,
                    "can_message": bool(
                        target_uid
                        and not is_self
                        and not blocked_by_viewer
                        and not blocked_viewer
                        and (
                            priv.get("allow_messages_from") == "everyone"
                            or (priv.get("allow_messages_from") == "friends_only" and is_friend)
                        )
                    ),
                    "can_friend_request": bool(
                        target_uid
                        and not is_self
                        and not blocked_by_viewer
                        and not blocked_viewer
                        and not is_friend
                        and priv.get("allow_friend_requests", True)
                    ),
                    "followers_count": followers_count,
                    "following_count": following_count,
                    "friends_count": friends_count,
                    "mutual_friends_count": len(mutual_friends),
                    "mutual_friends": mutual_friends[:20],
                    "shared_interests": shared_interests,
                    "publications": publications,
                    "published_research": saved_papers,
                    "recent_posts": recent_posts,
                    "posts_count": posts_count,
                    "followers": followers_list if (is_self or priv.get("show_followers", True)) else [],
                    "following": following_list if (is_self or priv.get("show_followers", True)) else [],
                    "friends": friends_list,
                }

    def update_my_profile(
        self,
        *,
        user_id: str,
        full_name: str,
        university_id: str | None = None,
        department: str | None = None,
        batch_year: int | None = None,
        bio: str | None = None,
        homepage_url: str | None = None,
        publications_url: str | None = None,
        interests: list[str] | None = None,
        skills: list[str] | None = None,
        topics: list[str] | None = None,
        privacy_settings: dict[str, Any] | None = None,
        new_password: str | None = None,
    ) -> dict[str, Any]:
        """Update authenticated user's profile fields ONLY (never elevates role privileges)."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT user_id, email, role, department, privacy_settings, interests, skills, topics FROM user_profiles WHERE user_id = %s",
                    (user_id,),
                )
                existing = cur.fetchone()
                if not existing:
                    raise LookupError("Authenticated user profile not found.")

                clean_interests = _clean_str_list(interests) if interests is not None else list(existing.get("interests") or [])
                clean_skills = _clean_str_list(skills) if skills is not None else list(existing.get("skills") or [])
                clean_topics = _clean_str_list(topics) if topics is not None else list(existing.get("topics") or [])
                merged_privacy = _merge_privacy(existing.get("privacy_settings"), privacy_settings)
                clean_dept = (department or existing.get("department") or "CSE").strip().upper()

                if new_password and len(new_password) >= 6:
                    pwd_hash = hash_password(new_password)
                    cur.execute(
                        """
                        UPDATE user_profiles
                        SET full_name = %s,
                            university_id = %s,
                            department = %s,
                            batch_year = %s,
                            bio = %s,
                            homepage_url = %s,
                            publications_url = %s,
                            interests = %s,
                            skills = %s,
                            topics = %s,
                            privacy_settings = %s,
                            password_hash = %s,
                            updated_at = NOW()
                        WHERE user_id = %s
                        """,
                        (
                            full_name.strip(),
                            university_id.strip() if university_id and university_id.strip() else None,
                            clean_dept,
                            batch_year,
                            bio.strip() if bio and bio.strip() else None,
                            homepage_url.strip() if homepage_url and homepage_url.strip() else None,
                            publications_url.strip() if publications_url and publications_url.strip() else None,
                            Jsonb(clean_interests),
                            Jsonb(clean_skills),
                            Jsonb(clean_topics),
                            Jsonb(merged_privacy),
                            pwd_hash,
                            user_id,
                        ),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE user_profiles
                        SET full_name = %s,
                            university_id = %s,
                            department = %s,
                            batch_year = %s,
                            bio = %s,
                            homepage_url = %s,
                            publications_url = %s,
                            interests = %s,
                            skills = %s,
                            topics = %s,
                            privacy_settings = %s,
                            updated_at = NOW()
                        WHERE user_id = %s
                        """,
                        (
                            full_name.strip(),
                            university_id.strip() if university_id and university_id.strip() else None,
                            clean_dept,
                            batch_year,
                            bio.strip() if bio and bio.strip() else None,
                            homepage_url.strip() if homepage_url and homepage_url.strip() else None,
                            publications_url.strip() if publications_url and publications_url.strip() else None,
                            Jsonb(clean_interests),
                            Jsonb(clean_skills),
                            Jsonb(clean_topics),
                            Jsonb(merged_privacy),
                            user_id,
                        ),
                    )

                # Mirror profile attributes onto university_members
                self._ensure_member_row(cur, user_id)
                cur.execute(
                    """
                    UPDATE university_members
                    SET name = %s,
                        department = %s,
                        bio = %s,
                        homepage_url = %s,
                        publications_url = %s,
                        interests = %s,
                        skills = %s,
                        topics = %s,
                        privacy_settings = %s
                    WHERE user_id = %s
                    """,
                    (
                        full_name.strip(),
                        clean_dept,
                        bio.strip() if bio and bio.strip() else None,
                        homepage_url.strip() if homepage_url and homepage_url.strip() else None,
                        publications_url.strip() if publications_url and publications_url.strip() else None,
                        Jsonb(clean_interests),
                        Jsonb(clean_skills),
                        Jsonb(clean_topics),
                        Jsonb(merged_privacy),
                        user_id,
                    ),
                )
            conn.commit()
        profile = self.get_full_profile(user_id, viewer_user_id=user_id)
        assert profile is not None
        return profile

    def set_avatar_url(self, *, user_id: str, avatar_url: str) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE user_profiles SET avatar_url = %s, updated_at = NOW() WHERE user_id = %s",
                    (avatar_url, user_id),
                )
                cur.execute("UPDATE university_members SET avatar_url = %s WHERE user_id = %s", (avatar_url, user_id))
            conn.commit()
        profile = self.get_full_profile(user_id, viewer_user_id=user_id)
        assert profile is not None
        return profile

    def list_publications(self, target_user_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, user_id, title, authors, venue, published_year, doi, arxiv_id, url, paper_id, created_at
                    FROM user_publications
                    WHERE user_id = %s
                    ORDER BY published_year DESC NULLS LAST, id DESC
                    """,
                    (target_user_id,),
                )
                return [dict(r) for r in cur.fetchall()]

    def add_publication(
        self,
        *,
        user_id: str,
        title: str,
        authors: list[str] | None = None,
        venue: str | None = None,
        published_year: int | None = None,
        doi: str | None = None,
        arxiv_id: str | None = None,
        url: str | None = None,
        paper_id: int | None = None,
    ) -> dict[str, Any]:
        if paper_id is not None and not self.store.user_can_access_document(int(paper_id), user_id):
            raise PermissionError("You do not have access to link this paper.")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO user_publications
                        (user_id, title, authors, venue, published_year, doi, arxiv_id, url, paper_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING *
                    """,
                    (
                        user_id,
                        title.strip(),
                        Jsonb(_clean_str_list(authors)),
                        venue.strip() if venue and venue.strip() else None,
                        published_year,
                        doi.strip() if doi and doi.strip() else None,
                        arxiv_id.strip() if arxiv_id and arxiv_id.strip() else None,
                        url.strip() if url and url.strip() else None,
                        paper_id,
                    ),
                )
                row = dict(cur.fetchone())
            conn.commit()
        return row

    def delete_publication(self, *, user_id: str, publication_id: int) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT user_id FROM user_publications WHERE id = %s", (publication_id,))
                row = cur.fetchone()
                if not row:
                    return False
                if row["user_id"] != user_id:
                    raise PermissionError("You can only remove your own publication links.")
                cur.execute("DELETE FROM user_publications WHERE id = %s AND user_id = %s", (publication_id, user_id))
            conn.commit()
        return True

    # ── Feature 6: Friends, Requests, Mutuals, Blocks & Network Graph ─────────

    def _list_friends_cur(self, cur, target_user_id: str, *, viewer_user_id: str | None = None) -> list[dict[str, Any]]:
        cur.execute(
            """
            SELECT u.user_id, um.id AS member_id, u.full_name, u.email, u.role, u.department,
                   u.batch_year, u.avatar_url, u.bio, u.interests, u.skills, u.topics,
                   u.privacy_settings, f.created_at AS friends_since
            FROM friendships f
            INNER JOIN user_profiles u
                ON u.user_id = CASE WHEN f.user_low_id = %s THEN f.user_high_id ELSE f.user_low_id END
            LEFT JOIN university_members um ON um.user_id = u.user_id
            WHERE f.user_low_id = %s OR f.user_high_id = %s
            ORDER BY u.full_name ASC
            """,
            (target_user_id, target_user_id, target_user_id),
        )
        out = []
        for r in cur.fetchall():
            d = self._user_summary(dict(r), viewer_user_id=viewer_user_id)
            d["friends_since"] = r["friends_since"].isoformat() if r.get("friends_since") else None
            out.append(d)
        return out

    def _list_mutual_friends_cur(
        self,
        cur,
        user_a: str,
        user_b: str,
        *,
        viewer_user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if user_a == user_b:
            return []
        cur.execute(
            """
            WITH fa AS (
                SELECT CASE WHEN user_low_id = %s THEN user_high_id ELSE user_low_id END AS fid
                FROM friendships WHERE user_low_id = %s OR user_high_id = %s
            ),
            fb AS (
                SELECT CASE WHEN user_low_id = %s THEN user_high_id ELSE user_low_id END AS fid
                FROM friendships WHERE user_low_id = %s OR user_high_id = %s
            )
            SELECT u.user_id, um.id AS member_id, u.full_name, u.email, u.role, u.department,
                   u.batch_year, u.avatar_url, u.bio, u.interests, u.skills, u.topics, u.privacy_settings
            FROM fa
            INNER JOIN fb ON fb.fid = fa.fid
            INNER JOIN user_profiles u ON u.user_id = fa.fid
            LEFT JOIN university_members um ON um.user_id = u.user_id
            ORDER BY u.full_name ASC
            """,
            (user_a, user_a, user_a, user_b, user_b, user_b),
        )
        return [self._user_summary(dict(r), viewer_user_id=viewer_user_id) for r in cur.fetchall()]

    def list_friends(self, user_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                friends = self._list_friends_cur(cur, user_id, viewer_user_id=user_id)
                for fr in friends:
                    if fr.get("user_id"):
                        mutuals = self._list_mutual_friends_cur(cur, user_id, str(fr["user_id"]), viewer_user_id=user_id)
                        fr["mutual_friends_count"] = len(mutuals)
                return friends

    def list_mutual_friends(self, viewer_user_id: str, target_user_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT user_id, privacy_settings FROM user_profiles WHERE user_id = %s", (target_user_id,))
                target = cur.fetchone()
                if not target:
                    raise LookupError("Researcher not found.")
                priv = _merge_privacy(target.get("privacy_settings"))
                if viewer_user_id != target_user_id and not priv.get("show_friends", True):
                    return {"count": 0, "hidden_by_privacy": True, "items": []}
                items = self._list_mutual_friends_cur(cur, viewer_user_id, target_user_id, viewer_user_id=viewer_user_id)
                return {"count": len(items), "hidden_by_privacy": False, "items": items}

    def list_friend_requests(self, user_id: str) -> dict[str, list[dict[str, Any]]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT fr.id, fr.sender_user_id, fr.receiver_user_id, fr.status, fr.message, fr.created_at,
                           u.user_id, um.id AS member_id, u.full_name, u.email, u.role, u.department,
                           u.batch_year, u.avatar_url, u.bio, u.interests, u.skills, u.topics, u.privacy_settings
                    FROM friend_requests fr
                    INNER JOIN user_profiles u ON u.user_id = fr.sender_user_id
                    LEFT JOIN university_members um ON um.user_id = u.user_id
                    WHERE fr.receiver_user_id = %s AND fr.status = 'pending'
                    ORDER BY fr.created_at DESC
                    """,
                    (user_id,),
                )
                incoming = []
                for r in cur.fetchall():
                    d = dict(r)
                    summary = self._user_summary(d, viewer_user_id=user_id)
                    mutuals = self._list_mutual_friends_cur(cur, user_id, d["sender_user_id"], viewer_user_id=user_id)
                    incoming.append(
                        {
                            "id": int(d["id"]),
                            "sender_user_id": d["sender_user_id"],
                            "receiver_user_id": d["receiver_user_id"],
                            "status": d["status"],
                            "message": d.get("message"),
                            "created_at": d["created_at"].isoformat() if d.get("created_at") else None,
                            "user": summary,
                            "mutual_friends_count": len(mutuals),
                        }
                    )

                cur.execute(
                    """
                    SELECT fr.id, fr.sender_user_id, fr.receiver_user_id, fr.status, fr.message, fr.created_at,
                           u.user_id, um.id AS member_id, u.full_name, u.email, u.role, u.department,
                           u.batch_year, u.avatar_url, u.bio, u.interests, u.skills, u.topics, u.privacy_settings
                    FROM friend_requests fr
                    INNER JOIN user_profiles u ON u.user_id = fr.receiver_user_id
                    LEFT JOIN university_members um ON um.user_id = u.user_id
                    WHERE fr.sender_user_id = %s AND fr.status = 'pending'
                    ORDER BY fr.created_at DESC
                    """,
                    (user_id,),
                )
                outgoing = []
                for r in cur.fetchall():
                    d = dict(r)
                    outgoing.append(
                        {
                            "id": int(d["id"]),
                            "sender_user_id": d["sender_user_id"],
                            "receiver_user_id": d["receiver_user_id"],
                            "status": d["status"],
                            "message": d.get("message"),
                            "created_at": d["created_at"].isoformat() if d.get("created_at") else None,
                            "user": self._user_summary(d, viewer_user_id=user_id),
                        }
                    )
                return {"incoming": incoming, "outgoing": outgoing}

    def send_friend_request(
        self,
        *,
        sender_user_id: str,
        receiver_user_id: str,
        message: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        if sender_user_id == receiver_user_id:
            raise ValueError("You cannot send a friend request to yourself.")

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT full_name FROM user_profiles WHERE user_id = %s", (sender_user_id,))
                sender_row = cur.fetchone()
                cur.execute(
                    "SELECT user_id, full_name, privacy_settings FROM user_profiles WHERE user_id = %s",
                    (receiver_user_id,),
                )
                recv_row = cur.fetchone()
                if not sender_row or not recv_row:
                    raise LookupError("Target researcher account not found.")

                v_blocked, r_blocked = self._block_state(cur, sender_user_id, receiver_user_id)
                if v_blocked or r_blocked:
                    raise PermissionError("Friend requests are unavailable due to block settings.")

                priv = _merge_privacy(recv_row.get("privacy_settings"))
                if not priv.get("allow_friend_requests", True):
                    raise PermissionError("This researcher has disabled incoming friend requests.")

                if self._are_friends(cur, sender_user_id, receiver_user_id):
                    raise ValueError("You are already friends with this researcher.")

                cur.execute(
                    """
                    SELECT id, sender_user_id, receiver_user_id
                    FROM friend_requests
                    WHERE status = 'pending'
                      AND ((sender_user_id = %s AND receiver_user_id = %s)
                        OR (sender_user_id = %s AND receiver_user_id = %s))
                    LIMIT 1
                    """,
                    (sender_user_id, receiver_user_id, receiver_user_id, sender_user_id),
                )
                existing = cur.fetchone()
                if existing:
                    if existing["sender_user_id"] == receiver_user_id:
                        raise ValueError("This researcher has already sent you a pending friend request. Accept it in Friends Zone.")
                    raise ValueError("Friend request already pending.")

                cur.execute(
                    """
                    INSERT INTO friend_requests (sender_user_id, receiver_user_id, status, message)
                    VALUES (%s, %s, 'pending', %s)
                    RETURNING id, sender_user_id, receiver_user_id, status, message, created_at
                    """,
                    (sender_user_id, receiver_user_id, message.strip()[:300] if message and message.strip() else None),
                )
                req_row = dict(cur.fetchone())
                notif = self._create_notification(
                    cur,
                    user_id=receiver_user_id,
                    actor_user_id=sender_user_id,
                    notif_type="friend_request",
                    title=f"{sender_row['full_name']} sent you a friend request",
                    body=(message or "Connect on Research Commons for XYZ University").strip()[:200],
                    link_path="/friends",
                    metadata={"request_id": int(req_row["id"]), "sender_user_id": sender_user_id},
                    dedup_key=f"friend_req:{sender_user_id}:{receiver_user_id}",
                )
            conn.commit()
        req_row["created_at"] = req_row["created_at"].isoformat() if req_row.get("created_at") else None
        return req_row, notif

    def respond_friend_request(
        self,
        *,
        user_id: str,
        request_id: int,
        accept: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM friend_requests WHERE id = %s", (request_id,))
                req = cur.fetchone()
                if not req:
                    raise LookupError("Friend request not found.")
                if req["receiver_user_id"] != user_id:
                    raise PermissionError("Only the recipient can respond to this friend request.")
                if req["status"] != "pending":
                    raise ValueError(f"Friend request is already {req['status']}.")

                new_status = "accepted" if accept else "rejected"
                cur.execute(
                    """
                    UPDATE friend_requests
                    SET status = %s, responded_at = NOW()
                    WHERE id = %s
                    RETURNING id, sender_user_id, receiver_user_id, status, responded_at
                    """,
                    (new_status, request_id),
                )
                updated = dict(cur.fetchone())

                notif: dict[str, Any] | None = None
                if accept:
                    low, high = _pair_ids(req["sender_user_id"], req["receiver_user_id"])
                    cur.execute(
                        "INSERT INTO friendships (user_low_id, user_high_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                        (low, high),
                    )
                    cur.execute("SELECT full_name FROM user_profiles WHERE user_id = %s", (user_id,))
                    recv = cur.fetchone()
                    recv_name = recv["full_name"] if recv else "A researcher"
                    notif = self._create_notification(
                        cur,
                        user_id=req["sender_user_id"],
                        actor_user_id=user_id,
                        notif_type="friend_accepted",
                        title=f"{recv_name} accepted your friend request",
                        body="You are now mutual friends on Research Commons for XYZ University.",
                        link_path=f"/profile/{user_id}",
                        metadata={"friend_user_id": user_id},
                        dedup_key=f"friend_acc:{request_id}",
                    )
            conn.commit()
        updated["responded_at"] = updated["responded_at"].isoformat() if updated.get("responded_at") else None
        return updated, notif

    def cancel_friend_request(self, *, user_id: str, request_id: int) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM friend_requests WHERE id = %s", (request_id,))
                req = cur.fetchone()
                if not req:
                    raise LookupError("Friend request not found.")
                if req["sender_user_id"] != user_id:
                    raise PermissionError("Only the sender can cancel an outgoing friend request.")
                if req["status"] != "pending":
                    raise ValueError(f"Friend request is already {req['status']}.")
                cur.execute(
                    "UPDATE friend_requests SET status = 'cancelled', responded_at = NOW() WHERE id = %s",
                    (request_id,),
                )
            conn.commit()
        return {"id": request_id, "status": "cancelled"}

    def unfriend(self, *, user_id: str, target_user_id: str) -> dict[str, Any]:
        low, high = _pair_ids(user_id, target_user_id)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM friendships WHERE user_low_id = %s AND user_high_id = %s", (low, high))
                removed = cur.rowcount > 0
            conn.commit()
        return {"status": "unfriended" if removed else "not_friends", "user_id": target_user_id}

    def set_block(self, *, blocker_user_id: str, blocked_user_id: str, block: bool) -> dict[str, Any]:
        if blocker_user_id == blocked_user_id:
            raise ValueError("You cannot block yourself.")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM user_profiles WHERE user_id = %s", (blocked_user_id,))
                if not cur.fetchone():
                    raise LookupError("Target user not found.")
                if block:
                    cur.execute(
                        "INSERT INTO user_blocks (blocker_user_id, blocked_user_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                        (blocker_user_id, blocked_user_id),
                    )
                    # Also cancel pending requests & remove friendship symmetrically on block
                    low, high = _pair_ids(blocker_user_id, blocked_user_id)
                    cur.execute("DELETE FROM friendships WHERE user_low_id = %s AND user_high_id = %s", (low, high))
                    cur.execute(
                        """
                        UPDATE friend_requests
                        SET status = 'cancelled', responded_at = NOW()
                        WHERE status = 'pending'
                          AND ((sender_user_id = %s AND receiver_user_id = %s)
                            OR (sender_user_id = %s AND receiver_user_id = %s))
                        """,
                        (blocker_user_id, blocked_user_id, blocked_user_id, blocker_user_id),
                    )
                else:
                    cur.execute(
                        "DELETE FROM user_blocks WHERE blocker_user_id = %s AND blocked_user_id = %s",
                        (blocker_user_id, blocked_user_id),
                    )
            conn.commit()
        return {"blocked": block, "user_id": blocked_user_id}

    def get_friend_suggestions(self, user_id: str, *, limit: int = 12) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT department, interests, skills, topics FROM user_profiles WHERE user_id = %s",
                    (user_id,),
                )
                me = cur.fetchone()
                if not me:
                    return []
                my_dept = (me.get("department") or "").upper()
                my_terms = {
                    str(x).strip().lower()
                    for x in ([*(me.get("interests") or []), *(me.get("topics") or []), *(me.get("skills") or [])])
                    if str(x).strip()
                }
                cur.execute(
                    "SELECT group_id FROM group_members WHERE user_id = %s",
                    (user_id,),
                )
                my_groups = {int(r["group_id"]) for r in cur.fetchall()}

                # Exclude self, current friends, pending requests, and blocks
                cur.execute(
                    """
                    SELECT u.user_id, um.id AS member_id, u.full_name, u.email, u.role, u.department,
                           u.batch_year, u.avatar_url, u.bio, u.interests, u.skills, u.topics, u.privacy_settings
                    FROM user_profiles u
                    LEFT JOIN university_members um ON um.user_id = u.user_id
                    WHERE u.user_id <> %s
                      AND NOT EXISTS (
                          SELECT 1 FROM friendships f
                          WHERE (f.user_low_id = LEAST(%s, u.user_id) AND f.user_high_id = GREATEST(%s, u.user_id))
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM friend_requests fr
                          WHERE fr.status = 'pending'
                            AND ((fr.sender_user_id = %s AND fr.receiver_user_id = u.user_id)
                              OR (fr.sender_user_id = u.user_id AND fr.receiver_user_id = %s))
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM user_blocks ub
                          WHERE (ub.blocker_user_id = %s AND ub.blocked_user_id = u.user_id)
                             OR (ub.blocker_user_id = u.user_id AND ub.blocked_user_id = %s)
                      )
                    LIMIT 120
                    """,
                    (user_id, user_id, user_id, user_id, user_id, user_id, user_id),
                )
                candidates = list(cur.fetchall())
                scored: list[dict[str, Any]] = []
                for c in candidates:
                    cid = c["user_id"]
                    priv = _merge_privacy(c.get("privacy_settings"))
                    if not priv.get("allow_friend_requests", True):
                        continue
                    mutuals = self._list_mutual_friends_cur(cur, user_id, cid, viewer_user_id=user_id)
                    m_cnt = len(mutuals)
                    c_terms = [str(x).strip() for x in ([*(c.get("interests") or []), *(c.get("topics") or []), *(c.get("skills") or [])]) if str(x).strip()]
                    shared_int = [t for t in c_terms if t.lower() in my_terms]
                    shared_dedup = list(dict.fromkeys(shared_int))
                    same_dept = bool(my_dept and (c.get("department") or "").upper() == my_dept)

                    shared_groups = 0
                    if my_groups:
                        cur.execute("SELECT group_id FROM group_members WHERE user_id = %s", (cid,))
                        shared_groups = len(my_groups & {int(r["group_id"]) for r in cur.fetchall()})

                    score = round(
                        m_cnt * 3.0 + len(shared_dedup) * 2.0 + shared_groups * 2.0 + (1.5 if same_dept else 0.0),
                        2,
                    )
                    reasons: list[str] = []
                    if m_cnt > 0:
                        reasons.append(f"{m_cnt} mutual friend{'s' if m_cnt != 1 else ''}")
                    if shared_dedup:
                        reasons.append(f"Shared interests: {', '.join(shared_dedup[:3])}")
                    if shared_groups > 0:
                        reasons.append(f"{shared_groups} shared research group{'s' if shared_groups != 1 else ''}")
                    if same_dept:
                        reasons.append(f"Same department: {c.get('department')}")
                    if not reasons:
                        reasons.append("Active researcher at XYZ University")

                    item = self._user_summary(dict(c), viewer_user_id=user_id)
                    item["mutual_friends_count"] = m_cnt
                    item["shared_interests"] = shared_dedup[:6]
                    item["score"] = score
                    item["reasons"] = reasons
                    scored.append(item)

                scored.sort(key=lambda x: (-x["score"], -x["mutual_friends_count"], x["full_name"]))
                return scored[:limit]

    def get_user_network_graph(self, target_user_id: str, *, viewer_user_id: str | None = None) -> dict[str, Any]:
        """Build interactive ego-network nodes & edges (friends, mutuals, interests, groups, department)."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT u.user_id, um.id AS member_id, u.full_name, u.email, u.role, u.department,
                           u.avatar_url, u.interests, u.topics, u.skills, u.privacy_settings
                    FROM user_profiles u
                    LEFT JOIN university_members um ON um.user_id = u.user_id
                    WHERE u.user_id = %s
                    """,
                    (target_user_id,),
                )
                center = cur.fetchone()
                if not center:
                    raise LookupError("Researcher account not found.")

                nodes_by_id: dict[str, dict[str, Any]] = {}
                edges: list[dict[str, Any]] = []

                def add_node(row: dict[str, Any], *, relation: str) -> None:
                    uid = str(row["user_id"])
                    if uid not in nodes_by_id:
                        s = self._user_summary(row, viewer_user_id=viewer_user_id)
                        s["relation"] = relation
                        nodes_by_id[uid] = s

                add_node(dict(center), relation="self")
                center_terms = {
                    str(x).strip().lower()
                    for x in ([*(center.get("interests") or []), *(center.get("topics") or []), *(center.get("skills") or [])])
                    if str(x).strip()
                }
                center_dept = (center.get("department") or "").upper()

                priv = _merge_privacy(center.get("privacy_settings"))
                can_see_friends = (viewer_user_id == target_user_id) or bool(priv.get("show_friends", True))
                friend_ids: set[str] = set()
                if can_see_friends:
                    friends = self._list_friends_cur(cur, target_user_id, viewer_user_id=viewer_user_id)
                    for fr in friends[:30]:
                        fid = str(fr["user_id"])
                        friend_ids.add(fid)
                        is_mutual = bool(viewer_user_id and viewer_user_id != target_user_id and self._are_friends(cur, viewer_user_id, fid))
                        nodes_by_id[fid] = {**fr, "relation": "mutual_friend" if is_mutual else "friend"}
                        edges.append(
                            {
                                "source": target_user_id,
                                "target": fid,
                                "edge_type": "mutual_friend" if is_mutual else "friend",
                                "label": "Mutual Friend" if is_mutual else "Friend",
                            }
                        )

                # Peers in same research groups
                cur.execute(
                    """
                    SELECT DISTINCT gm2.user_id, um.id AS member_id, u.full_name, u.email, u.role,
                                    u.department, u.avatar_url, u.interests, u.skills, u.topics,
                                    u.privacy_settings, g.name AS group_name
                    FROM group_members gm1
                    INNER JOIN group_members gm2 ON gm2.group_id = gm1.group_id AND gm2.user_id <> gm1.user_id
                    INNER JOIN groups g ON g.id = gm1.group_id
                    INNER JOIN user_profiles u ON u.user_id = gm2.user_id
                    LEFT JOIN university_members um ON um.user_id = u.user_id
                    WHERE gm1.user_id = %s
                    LIMIT 25
                    """,
                    (target_user_id,),
                )
                for r in cur.fetchall():
                    uid = str(r["user_id"])
                    add_node(dict(r), relation="friend" if uid in friend_ids else "group_peer")
                    edges.append(
                        {
                            "source": target_user_id,
                            "target": uid,
                            "edge_type": "same_group",
                            "label": f"Group: {r['group_name']}",
                        }
                    )

                # Shared interests & department peers
                cur.execute(
                    """
                    SELECT u.user_id, um.id AS member_id, u.full_name, u.email, u.role, u.department,
                           u.avatar_url, u.interests, u.skills, u.topics, u.privacy_settings
                    FROM user_profiles u
                    LEFT JOIN university_members um ON um.user_id = u.user_id
                    WHERE u.user_id <> %s
                    LIMIT 40
                    """,
                    (target_user_id,),
                )
                for r in cur.fetchall():
                    uid = str(r["user_id"])
                    r_terms = {
                        str(x).strip().lower()
                        for x in ([*(r.get("interests") or []), *(r.get("topics") or []), *(r.get("skills") or [])])
                        if str(x).strip()
                    }
                    shared = center_terms & r_terms
                    same_dept = bool(center_dept and (r.get("department") or "").upper() == center_dept)
                    if shared or same_dept:
                        add_node(dict(r), relation="friend" if uid in friend_ids else ("shared_interest" if shared else "department_peer"))
                    if shared:
                        edges.append(
                            {
                                "source": target_user_id,
                                "target": uid,
                                "edge_type": "shared_interest",
                                "label": f"{len(shared)} shared interest{'s' if len(shared) != 1 else ''}",
                            }
                        )
                    elif same_dept:
                        edges.append(
                            {
                                "source": target_user_id,
                                "target": uid,
                                "edge_type": "same_department",
                                "label": f"Dept: {r.get('department')}",
                            }
                        )

                return {
                    "center_user_id": target_user_id,
                    "nodes": list(nodes_by_id.values())[:45],
                    "edges": edges,
                    "stats": {
                        "node_count": min(len(nodes_by_id), 45),
                        "edge_count": len(edges),
                        "friends_count": len(friend_ids),
                    },
                }

    # ── Feature 3: Private 1-to-1 Messaging ───────────────────────────────────

    def _validate_shared_paper_reference(self, cur, *, sender_user_id: str, content_type: str, shared_payload: dict[str, Any]) -> dict[str, Any]:
        payload = dict(shared_payload or {})
        if content_type in {"paper", "document"} and payload.get("paper_id") is not None:
            pid = int(payload["paper_id"])
            if not self.store.user_can_access_document(pid, sender_user_id):
                raise PermissionError("You do not have permission to share this document.")
            cur.execute("SELECT id, title, visibility, source, published_year, authors FROM papers WHERE id = %s", (pid,))
            prow = cur.fetchone()
            if not prow:
                raise LookupError(f"Paper #{pid} not found.")
            if prow["visibility"] == "private":
                raise PermissionError(
                    "Private uploaded PDFs cannot be sent or shared into chats/groups directly. Grant document access or set visibility to shared/public."
                )
            payload.setdefault("title", prow["title"])
            payload.setdefault("published_year", prow.get("published_year"))
            payload.setdefault("source", prow.get("source"))
            payload["visibility"] = prow["visibility"]
        return payload

    def start_or_get_conversation(self, *, user_id: str, target_user_id: str) -> dict[str, Any]:
        if user_id == target_user_id:
            raise ValueError("Cannot open a direct message conversation with yourself.")
        pair_key = _direct_pair_key(user_id, target_user_id)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT user_id, full_name, privacy_settings FROM user_profiles WHERE user_id = %s",
                    (target_user_id,),
                )
                target = cur.fetchone()
                if not target:
                    raise LookupError("Recipient researcher not found.")

                v_blocked, t_blocked = self._block_state(cur, user_id, target_user_id)
                if v_blocked or t_blocked:
                    raise PermissionError("Cannot message this researcher due to block settings.")

                priv = _merge_privacy(target.get("privacy_settings"))
                allow = priv.get("allow_messages_from", "everyone")
                if allow == "nobody":
                    raise PermissionError("This researcher does not accept private messages.")
                if allow == "friends_only" and not self._are_friends(cur, user_id, target_user_id):
                    raise PermissionError("This researcher accepts private messages from friends only.")

                cur.execute(
                    """
                    INSERT INTO conversations (kind, direct_pair_key, created_by_user_id)
                    VALUES ('direct', %s, %s)
                    ON CONFLICT (direct_pair_key) DO UPDATE SET kind = EXCLUDED.kind
                    RETURNING id
                    """,
                    (pair_key, user_id),
                )
                conv_id = int(cur.fetchone()["id"])
                for uid in (user_id, target_user_id):
                    cur.execute(
                        """
                        INSERT INTO conversation_participants (conversation_id, user_id, archived, deleted_at)
                        VALUES (%s, %s, FALSE, NULL)
                        ON CONFLICT (conversation_id, user_id) DO UPDATE SET
                            deleted_at = CASE WHEN conversation_participants.user_id = %s THEN NULL ELSE conversation_participants.deleted_at END
                        """,
                        (conv_id, uid, user_id),
                    )
            conn.commit()
        return self.get_conversation_detail(conv_id, user_id=user_id)

    def list_conversations(
        self,
        *,
        user_id: str,
        archived: bool = False,
        query: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT c.id, c.last_message_at, cp.last_read_at, cp.archived, cp.cleared_before_at,
                           peer.user_id AS peer_user_id, um.id AS peer_member_id,
                           peer.full_name AS peer_name, peer.role AS peer_role,
                           peer.department AS peer_department, peer.avatar_url AS peer_avatar_url,
                           peer.email AS peer_email, peer.privacy_settings AS peer_privacy
                    FROM conversation_participants cp
                    INNER JOIN conversations c ON c.id = cp.conversation_id
                    INNER JOIN conversation_participants cp2 ON cp2.conversation_id = c.id AND cp2.user_id <> %s
                    INNER JOIN user_profiles peer ON peer.user_id = cp2.user_id
                    LEFT JOIN university_members um ON um.user_id = peer.user_id
                    WHERE cp.user_id = %s
                      AND cp.deleted_at IS NULL
                      AND cp.archived = %s
                    ORDER BY c.last_message_at DESC, c.id DESC
                    """,
                    (user_id, user_id, archived),
                )
                rows = list(cur.fetchall())
                q_low = (query or "").strip().lower()
                results: list[dict[str, Any]] = []
                for r in rows:
                    cid = int(r["id"])
                    if q_low and q_low not in (r["peer_name"] or "").lower() and q_low not in (r["peer_department"] or "").lower():
                        # Also match inside recent message text
                        cur.execute(
                            """
                            SELECT 1 FROM messages
                            WHERE conversation_id = %s
                              AND created_at > COALESCE(%s, '-infinity'::timestamptz)
                              AND LOWER(body) LIKE %s
                            LIMIT 1
                            """,
                            (cid, r.get("cleared_before_at"), f"%{q_low}%"),
                        )
                        if not cur.fetchone():
                            continue

                    cur.execute(
                        """
                        SELECT id, sender_user_id, content_type, body, created_at
                        FROM messages
                        WHERE conversation_id = %s
                          AND created_at > COALESCE(%s, '-infinity'::timestamptz)
                        ORDER BY id DESC
                        LIMIT 1
                        """,
                        (cid, r.get("cleared_before_at")),
                    )
                    last_msg = cur.fetchone()
                    cur.execute(
                        """
                        SELECT COUNT(*) AS cnt
                        FROM messages
                        WHERE conversation_id = %s
                          AND sender_user_id <> %s
                          AND created_at > GREATEST(
                              COALESCE(%s, 'epoch'::timestamptz),
                              COALESCE(%s, 'epoch'::timestamptz)
                          )
                        """,
                        (cid, user_id, r.get("last_read_at"), r.get("cleared_before_at")),
                    )
                    unread_count = int(cur.fetchone()["cnt"])
                    peer_blocked, peer_blocked_me = self._block_state(cur, user_id, str(r["peer_user_id"]))
                    results.append(
                        {
                            "id": cid,
                            "last_message_at": r["last_message_at"].isoformat() if r.get("last_message_at") else None,
                            "archived": bool(r.get("archived")),
                            "unread_count": unread_count,
                            "is_blocked": peer_blocked or peer_blocked_me,
                            "peer": self._user_summary(
                                {
                                    "user_id": r["peer_user_id"],
                                    "member_id": r.get("peer_member_id"),
                                    "full_name": r["peer_name"],
                                    "role": r["peer_role"],
                                    "department": r["peer_department"],
                                    "avatar_url": r.get("peer_avatar_url"),
                                    "email": r.get("peer_email"),
                                    "privacy_settings": r.get("peer_privacy"),
                                },
                                viewer_user_id=user_id,
                            ),
                            "last_message": {
                                "id": int(last_msg["id"]),
                                "sender_user_id": last_msg["sender_user_id"],
                                "content_type": last_msg["content_type"],
                                "body": last_msg["body"],
                                "created_at": last_msg["created_at"].isoformat(),
                            }
                            if last_msg
                            else None,
                        }
                    )
                return results

    def _hydrate_dm_messages(self, cur, rows: list[dict[str, Any]], *, viewer_user_id: str) -> list[dict[str, Any]]:
        if not rows:
            return []
        msg_ids = [int(r["id"]) for r in rows]
        cur.execute(
            """
            SELECT id, message_id, file_name, mime_type, size_bytes, paper_id, created_at
            FROM message_attachments
            WHERE message_id = ANY(%s)
            """,
            (msg_ids,),
        )
        atts_by_msg: dict[int, list[dict[str, Any]]] = {}
        for a in cur.fetchall():
            ad = dict(a)
            if ad.get("paper_id") and not self.store.user_can_access_document(int(ad["paper_id"]), viewer_user_id):
                continue
            atts_by_msg.setdefault(int(ad["message_id"]), []).append(
                {
                    "id": int(ad["id"]),
                    "file_name": ad["file_name"],
                    "mime_type": ad["mime_type"],
                    "size_bytes": int(ad["size_bytes"]),
                    "url": f"/api/messages/attachments/{int(ad['id'])}",
                }
            )
        out = []
        for r in rows:
            d = dict(r)
            out.append(
                {
                    "id": int(d["id"]),
                    "conversation_id": int(d["conversation_id"]),
                    "sender_user_id": d["sender_user_id"],
                    "sender_name": d.get("sender_name"),
                    "sender_avatar_url": d.get("sender_avatar_url"),
                    "client_msg_id": d.get("client_msg_id"),
                    "content_type": d["content_type"],
                    "body": d["body"],
                    "shared_payload": dict(d.get("shared_payload") or {}),
                    "attachments": atts_by_msg.get(int(d["id"]), []),
                    "created_at": d["created_at"].isoformat() if d.get("created_at") else None,
                }
            )
        return out

    def get_conversation_detail(
        self,
        conversation_id: int,
        *,
        user_id: str,
        limit: int = 80,
        after_id: int | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT last_read_at, archived, deleted_at, cleared_before_at FROM conversation_participants WHERE conversation_id = %s AND user_id = %s",
                    (conversation_id, user_id),
                )
                cp = cur.fetchone()
                if not cp:
                    raise PermissionError("You are not a participant in this private conversation.")

                cur.execute(
                    """
                    SELECT peer.user_id, um.id AS member_id, peer.full_name, peer.email, peer.role,
                           peer.department, peer.batch_year, peer.avatar_url, peer.privacy_settings
                    FROM conversation_participants cp2
                    INNER JOIN user_profiles peer ON peer.user_id = cp2.user_id
                    LEFT JOIN university_members um ON um.user_id = peer.user_id
                    WHERE cp2.conversation_id = %s AND cp2.user_id <> %s
                    LIMIT 1
                    """,
                    (conversation_id, user_id),
                )
                peer_row = cur.fetchone()
                peer_summary = self._user_summary(dict(peer_row), viewer_user_id=user_id) if peer_row else None
                blocked_by_me, blocked_me = (
                    self._block_state(cur, user_id, str(peer_row["user_id"])) if peer_row else (False, False)
                )

                # Fetch peer last_read_at for read receipts
                cur.execute(
                    "SELECT last_read_at FROM conversation_participants WHERE conversation_id = %s AND user_id <> %s LIMIT 1",
                    (conversation_id, user_id),
                )
                peer_cp = cur.fetchone()
                peer_last_read = peer_cp["last_read_at"].isoformat() if peer_cp and peer_cp.get("last_read_at") else None

                params: list[Any] = [conversation_id, cp.get("cleared_before_at")]
                after_sql = ""
                if after_id is not None:
                    after_sql = " AND m.id > %s"
                    params.append(int(after_id))
                params.append(limit)
                cur.execute(
                    f"""
                    SELECT m.*, u.full_name AS sender_name, u.avatar_url AS sender_avatar_url
                    FROM messages m
                    INNER JOIN user_profiles u ON u.user_id = m.sender_user_id
                    WHERE m.conversation_id = %s
                      AND m.created_at > COALESCE(%s, '-infinity'::timestamptz)
                      {after_sql}
                    ORDER BY m.id DESC
                    LIMIT %s
                    """,
                    tuple(params),
                )
                rows = list(reversed(list(cur.fetchall())))
                messages = self._hydrate_dm_messages(cur, rows, viewer_user_id=user_id)
                return {
                    "id": conversation_id,
                    "archived": bool(cp.get("archived")),
                    "peer": peer_summary,
                    "peer_last_read_at": peer_last_read,
                    "is_blocked_by_viewer": blocked_by_me,
                    "has_blocked_viewer": blocked_me,
                    "messages": messages,
                }

    def send_direct_message(
        self,
        *,
        conversation_id: int,
        sender_user_id: str,
        body: str,
        content_type: str = "text",
        shared_payload: dict[str, Any] | None = None,
        client_msg_id: str | None = None,
        attachment: dict[str, Any] | None = None,
        suppress_notification: bool = False,
    ) -> tuple[dict[str, Any], list[str], dict[str, Any] | None, bool]:
        clean_type = content_type if content_type in ALLOWED_MESSAGE_CONTENT_TYPES else "text"
        clean_body = (body or "").strip()
        if not clean_body and not shared_payload and not attachment:
            raise ValueError("Message body cannot be empty.")

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM conversation_participants WHERE conversation_id = %s AND user_id = %s",
                    (conversation_id, sender_user_id),
                )
                if not cur.fetchone():
                    raise PermissionError("You are not a participant in this conversation.")

                cur.execute(
                    "SELECT user_id FROM conversation_participants WHERE conversation_id = %s AND user_id <> %s",
                    (conversation_id, sender_user_id),
                )
                peer_ids = [str(r["user_id"]) for r in cur.fetchall()]
                for pid in peer_ids:
                    vb, pb = self._block_state(cur, sender_user_id, pid)
                    if vb or pb:
                        raise PermissionError("Messaging is blocked between you and this researcher.")
                    cur.execute("SELECT privacy_settings FROM user_profiles WHERE user_id = %s", (pid,))
                    pr = cur.fetchone()
                    allow = _merge_privacy(pr.get("privacy_settings") if pr else {}).get("allow_messages_from", "everyone")
                    if allow == "nobody":
                        raise PermissionError("Recipient has disabled incoming private messages.")
                    if allow == "friends_only" and not self._are_friends(cur, sender_user_id, pid):
                        raise PermissionError("Recipient only accepts private messages from friends.")

                validated_payload = self._validate_shared_paper_reference(
                    cur,
                    sender_user_id=sender_user_id,
                    content_type=clean_type,
                    shared_payload=shared_payload or {},
                )

                clean_cid = client_msg_id.strip()[:120] if client_msg_id and client_msg_id.strip() else None
                deduplicated = False
                inserted = None
                if clean_cid:
                    cur.execute(
                        """
                        INSERT INTO messages (conversation_id, sender_user_id, client_msg_id, content_type, body, shared_payload)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        ON CONFLICT (conversation_id, sender_user_id, client_msg_id) DO NOTHING
                        RETURNING *
                        """,
                        (conversation_id, sender_user_id, clean_cid, clean_type, clean_body, Jsonb(validated_payload)),
                    )
                    inserted = cur.fetchone()
                    if not inserted:
                        deduplicated = True
                        cur.execute(
                            """
                            SELECT m.*, u.full_name AS sender_name, u.avatar_url AS sender_avatar_url
                            FROM messages m
                            INNER JOIN user_profiles u ON u.user_id = m.sender_user_id
                            WHERE m.conversation_id = %s AND m.sender_user_id = %s AND m.client_msg_id = %s
                            """,
                            (conversation_id, sender_user_id, clean_cid),
                        )
                        existing = cur.fetchone()
                        assert existing is not None
                        msg_out = self._hydrate_dm_messages(cur, [dict(existing)], viewer_user_id=sender_user_id)[0]
                        return msg_out, peer_ids, None, True
                else:
                    cur.execute(
                        """
                        INSERT INTO messages (conversation_id, sender_user_id, client_msg_id, content_type, body, shared_payload)
                        VALUES (%s, %s, NULL, %s, %s, %s)
                        RETURNING *
                        """,
                        (conversation_id, sender_user_id, clean_type, clean_body, Jsonb(validated_payload)),
                    )
                    inserted = cur.fetchone()

                assert inserted is not None
                msg_id = int(inserted["id"])
                if attachment:
                    cur.execute(
                        """
                        INSERT INTO message_attachments
                            (message_id, uploader_user_id, file_name, stored_path, mime_type, size_bytes)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (
                            msg_id,
                            sender_user_id,
                            attachment["file_name"],
                            attachment["stored_path"],
                            attachment["mime_type"],
                            int(attachment["size_bytes"]),
                        ),
                    )

                cur.execute("UPDATE conversations SET last_message_at = NOW() WHERE id = %s", (conversation_id,))
                # Revive deleted threads for participants and advance sender's read pointer
                cur.execute(
                    """
                    UPDATE conversation_participants
                    SET deleted_at = NULL,
                        archived = CASE WHEN user_id <> %s THEN FALSE ELSE archived END,
                        last_read_at = CASE WHEN user_id = %s THEN NOW() ELSE last_read_at END
                    WHERE conversation_id = %s
                    """,
                    (sender_user_id, sender_user_id, conversation_id),
                )

                cur.execute("SELECT full_name, avatar_url FROM user_profiles WHERE user_id = %s", (sender_user_id,))
                sender_prof = cur.fetchone()
                sender_name = sender_prof["full_name"] if sender_prof else "Researcher"

                notif: dict[str, Any] | None = None
                if not suppress_notification:
                    for pid in peer_ids:
                        notif = self._create_notification(
                            cur,
                            user_id=pid,
                            actor_user_id=sender_user_id,
                            notif_type="direct_message",
                            title=f"New message from {sender_name}",
                            body=(clean_body or f"Shared a {clean_type.replace('_', ' ')}")[:180],
                            link_path=f"/messages?conversation={conversation_id}",
                            metadata={"conversation_id": conversation_id, "message_id": msg_id},
                            dedup_key=f"dm:{msg_id}",
                        )

                cur.execute(
                    """
                    SELECT m.*, u.full_name AS sender_name, u.avatar_url AS sender_avatar_url
                    FROM messages m
                    INNER JOIN user_profiles u ON u.user_id = m.sender_user_id
                    WHERE m.id = %s
                    """,
                    (msg_id,),
                )
                msg_row = cur.fetchone()
                msg_out = self._hydrate_dm_messages(cur, [dict(msg_row)], viewer_user_id=sender_user_id)[0]
            conn.commit()
        return msg_out, peer_ids, notif, deduplicated

    def mark_conversation_read(self, *, conversation_id: int, user_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE conversation_participants
                    SET last_read_at = NOW()
                    WHERE conversation_id = %s AND user_id = %s
                    RETURNING last_read_at
                    """,
                    (conversation_id, user_id),
                )
                row = cur.fetchone()
                if not row:
                    raise PermissionError("You are not a participant in this conversation.")
            conn.commit()
        return {"conversation_id": conversation_id, "last_read_at": row["last_read_at"].isoformat()}

    def update_conversation_state(
        self,
        *,
        conversation_id: int,
        user_id: str,
        archived: bool | None = None,
        delete_for_self: bool = False,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM conversation_participants WHERE conversation_id = %s AND user_id = %s",
                    (conversation_id, user_id),
                )
                if not cur.fetchone():
                    raise PermissionError("You are not a participant in this conversation.")
                if delete_for_self:
                    cur.execute(
                        """
                        UPDATE conversation_participants
                        SET deleted_at = NOW(), cleared_before_at = NOW()
                        WHERE conversation_id = %s AND user_id = %s
                        """,
                        (conversation_id, user_id),
                    )
                elif archived is not None:
                    cur.execute(
                        """
                        UPDATE conversation_participants
                        SET archived = %s
                        WHERE conversation_id = %s AND user_id = %s
                        """,
                        (bool(archived), conversation_id, user_id),
                    )
            conn.commit()
        return {"conversation_id": conversation_id, "deleted": delete_for_self, "archived": archived}

    def get_attachment_for_user(self, attachment_id: int, *, user_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT ma.*, m.conversation_id, gm.group_id
                    FROM message_attachments ma
                    LEFT JOIN messages m ON m.id = ma.message_id
                    LEFT JOIN group_messages gm ON gm.id = ma.group_message_id
                    WHERE ma.id = %s
                    """,
                    (attachment_id,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                if row.get("conversation_id") is not None:
                    cur.execute(
                        "SELECT 1 FROM conversation_participants WHERE conversation_id = %s AND user_id = %s",
                        (int(row["conversation_id"]), user_id),
                    )
                    if not cur.fetchone():
                        raise PermissionError("You are not authorized to download this private message attachment.")
                elif row.get("group_id") is not None:
                    cur.execute(
                        "SELECT 1 FROM group_members WHERE group_id = %s AND user_id = %s",
                        (int(row["group_id"]), user_id),
                    )
                    if not cur.fetchone():
                        raise PermissionError("Only group members can access group attachments.")
                elif row["uploader_user_id"] != user_id:
                    raise PermissionError("Unauthorized attachment access.")
                return dict(row)

    # ── Feature 4: Groups & Group Messaging ───────────────────────────────────

    def _get_group_member_role(self, cur, group_id: int, user_id: str) -> str | None:
        cur.execute("SELECT role FROM group_members WHERE group_id = %s AND user_id = %s", (group_id, user_id))
        r = cur.fetchone()
        return str(r["role"]) if r else None

    def create_group(
        self,
        *,
        owner_user_id: str,
        name: str,
        description: str = "",
        topics: list[str] | None = None,
        department: str | None = None,
        visibility: str = "public",
    ) -> dict[str, Any]:
        clean_name = " ".join((name or "").split()).strip()
        if len(clean_name) < 2:
            raise ValueError("Group name must be at least 2 characters.")
        clean_vis = visibility if visibility in {"public", "private"} else "public"
        clean_topics = _clean_str_list(topics)
        clean_dept = department.strip().upper() if department and department.strip() else None

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO groups (name, slug, description, topics, department, visibility, owner_user_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (clean_name, _slugify(clean_name), description.strip(), Jsonb(clean_topics), clean_dept, clean_vis, owner_user_id),
                )
                gid = int(cur.fetchone()["id"])
                cur.execute(
                    "INSERT INTO group_members (group_id, user_id, role, last_read_at) VALUES (%s, %s, 'owner', NOW())",
                    (gid, owner_user_id),
                )
            conn.commit()
        return self.get_group_detail(gid, user_id=owner_user_id)

    def list_groups(
        self,
        *,
        user_id: str,
        query: str | None = None,
        mine_only: bool = False,
        topic: str | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                where = ["(g.visibility = 'public' OR gm_me.user_id IS NOT NULL OR gi.id IS NOT NULL)"]
                params: list[Any] = [user_id, user_id]
                if mine_only:
                    where.append("gm_me.user_id IS NOT NULL")
                if query and query.strip():
                    ql = f"%{query.strip().lower()}%"
                    where.append("(LOWER(g.name) LIKE %s OR LOWER(g.description) LIKE %s OR LOWER(g.topics::text) LIKE %s)")
                    params.extend([ql, ql, ql])
                if topic and topic.strip():
                    where.append("LOWER(g.topics::text) LIKE %s")
                    params.append(f"%{topic.strip().lower()}%")

                cur.execute(
                    f"""
                    SELECT g.*, gm_me.role AS my_role, gm_me.last_read_at AS my_last_read_at,
                           gi.id AS pending_invitation_id,
                           (SELECT COUNT(*) FROM group_members gm WHERE gm.group_id = g.id) AS member_count,
                           (SELECT COUNT(*) FROM group_messages gm2
                            WHERE gm2.group_id = g.id AND gm_me.user_id IS NOT NULL
                              AND gm2.sender_user_id <> %s
                              AND gm2.created_at > COALESCE(gm_me.last_read_at, 'epoch'::timestamptz)
                           ) AS unread_count,
                           EXISTS(
                               SELECT 1 FROM group_join_requests gjr
                               WHERE gjr.group_id = g.id AND gjr.user_id = %s AND gjr.status = 'pending'
                           ) AS has_pending_request
                    FROM groups g
                    LEFT JOIN group_members gm_me ON gm_me.group_id = g.id AND gm_me.user_id = %s
                    LEFT JOIN group_invitations gi ON gi.group_id = g.id AND gi.invitee_user_id = %s AND gi.status = 'pending'
                    WHERE {' AND '.join(where)}
                    ORDER BY (gm_me.user_id IS NOT NULL) DESC, member_count DESC, g.updated_at DESC
                    LIMIT 120
                    """,
                    tuple([user_id, user_id, *params]),
                )
                groups = []
                for r in cur.fetchall():
                    d = dict(r)
                    d["is_member"] = d.get("my_role") is not None
                    d["created_at"] = d["created_at"].isoformat() if d.get("created_at") else None
                    d["updated_at"] = d["updated_at"].isoformat() if d.get("updated_at") else None
                    groups.append(d)

                # Pending group invitations for user
                cur.execute(
                    """
                    SELECT gi.id, gi.group_id, gi.inviter_user_id, gi.created_at,
                           g.name AS group_name, g.visibility, u.full_name AS inviter_name
                    FROM group_invitations gi
                    INNER JOIN groups g ON g.id = gi.group_id
                    INNER JOIN user_profiles u ON u.user_id = gi.inviter_user_id
                    WHERE gi.invitee_user_id = %s AND gi.status = 'pending'
                    ORDER BY gi.created_at DESC
                    """,
                    (user_id,),
                )
                invitations = [
                    {
                        "id": int(iv["id"]),
                        "group_id": int(iv["group_id"]),
                        "group_name": iv["group_name"],
                        "visibility": iv["visibility"],
                        "inviter_user_id": iv["inviter_user_id"],
                        "inviter_name": iv["inviter_name"],
                        "created_at": iv["created_at"].isoformat() if iv.get("created_at") else None,
                    }
                    for iv in cur.fetchall()
                ]
                return {"groups": groups, "invitations": invitations}

    def get_group_detail(self, group_id: int, *, user_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM groups WHERE id = %s", (group_id,))
                g = cur.fetchone()
                if not g:
                    raise LookupError("Group not found.")

                my_role = self._get_group_member_role(cur, group_id, user_id)
                cur.execute(
                    "SELECT id FROM group_invitations WHERE group_id = %s AND invitee_user_id = %s AND status = 'pending' LIMIT 1",
                    (group_id, user_id),
                )
                inv = cur.fetchone()
                if g["visibility"] == "private" and my_role is None and inv is None:
                    raise PermissionError("This is a private research group. You must be an invited or approved member to view its details.")

                cur.execute(
                    """
                    SELECT gm.role AS group_role, gm.joined_at, u.user_id, um.id AS member_id,
                           u.full_name, u.email, u.role, u.department, u.batch_year, u.avatar_url,
                           u.interests, u.skills, u.topics, u.privacy_settings
                    FROM group_members gm
                    INNER JOIN user_profiles u ON u.user_id = gm.user_id
                    LEFT JOIN university_members um ON um.user_id = u.user_id
                    WHERE gm.group_id = %s
                    ORDER BY CASE gm.role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 ELSE 2 END, gm.joined_at ASC
                    """,
                    (group_id,),
                )
                members = []
                for mr in cur.fetchall():
                    ms = self._user_summary(dict(mr), viewer_user_id=user_id)
                    ms["group_role"] = mr["group_role"]
                    ms["joined_at"] = mr["joined_at"].isoformat() if mr.get("joined_at") else None
                    members.append(ms)

                join_requests: list[dict[str, Any]] = []
                if my_role in {"owner", "admin"}:
                    cur.execute(
                        """
                        SELECT gjr.id, gjr.user_id, gjr.note, gjr.created_at,
                               u.full_name, u.department, u.role, u.avatar_url, u.email, u.privacy_settings
                        FROM group_join_requests gjr
                        INNER JOIN user_profiles u ON u.user_id = gjr.user_id
                        WHERE gjr.group_id = %s AND gjr.status = 'pending'
                        ORDER BY gjr.created_at ASC
                        """,
                        (group_id,),
                    )
                    for jr in cur.fetchall():
                        js = self._user_summary(dict(jr), viewer_user_id=user_id)
                        join_requests.append(
                            {
                                "id": int(jr["id"]),
                                "user_id": jr["user_id"],
                                "note": jr.get("note"),
                                "created_at": jr["created_at"].isoformat() if jr.get("created_at") else None,
                                "user": js,
                            }
                        )

                cur.execute(
                    "SELECT id FROM group_join_requests WHERE group_id = %s AND user_id = %s AND status = 'pending' LIMIT 1",
                    (group_id, user_id),
                )
                has_pending = cur.fetchone() is not None

                detail = dict(g)
                detail["my_role"] = my_role
                detail["is_member"] = my_role is not None
                detail["pending_invitation_id"] = int(inv["id"]) if inv else None
                detail["has_pending_request"] = has_pending
                detail["member_count"] = len(members)
                detail["members"] = members
                detail["join_requests"] = join_requests
                detail["created_at"] = detail["created_at"].isoformat() if detail.get("created_at") else None
                detail["updated_at"] = detail["updated_at"].isoformat() if detail.get("updated_at") else None
                return detail

    def update_group(
        self,
        *,
        group_id: int,
        actor_user_id: str,
        name: str | None = None,
        description: str | None = None,
        topics: list[str] | None = None,
        department: str | None = None,
        visibility: str | None = None,
        cover_image_url: str | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM groups WHERE id = %s", (group_id,))
                g = cur.fetchone()
                if not g:
                    raise LookupError("Group not found.")
                role = self._get_group_member_role(cur, group_id, actor_user_id)
                if role not in {"owner", "admin"}:
                    raise PermissionError("Only group owners or admins can edit group details.")

                new_name = name.strip() if name and name.strip() else g["name"]
                new_desc = description.strip() if description is not None else g["description"]
                new_topics = _clean_str_list(topics) if topics is not None else list(g.get("topics") or [])
                new_dept = department.strip().upper() if department is not None and department.strip() else (g.get("department") if department is None else None)
                new_vis = visibility if visibility in {"public", "private"} else g["visibility"]
                new_cover = cover_image_url if cover_image_url is not None else g.get("cover_image_url")

                cur.execute(
                    """
                    UPDATE groups
                    SET name = %s, description = %s, topics = %s, department = %s,
                        visibility = %s, cover_image_url = %s, updated_at = NOW()
                    WHERE id = %s
                    """,
                    (new_name, new_desc, Jsonb(new_topics), new_dept, new_vis, new_cover, group_id),
                )
            conn.commit()
        return self.get_group_detail(group_id, user_id=actor_user_id)

    def join_or_request_group(
        self,
        *,
        group_id: int,
        user_id: str,
        note: str | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Join a public group (or invited private group) or file a join request for a private group."""
        notifs: list[dict[str, Any]] = []
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, name, visibility FROM groups WHERE id = %s", (group_id,))
                g = cur.fetchone()
                if not g:
                    raise LookupError("Group not found.")
                if self._get_group_member_role(cur, group_id, user_id) is not None:
                    return {"status": "already_member", "group_id": group_id}, []

                # Accept invitation automatically if invited
                cur.execute(
                    "SELECT id FROM group_invitations WHERE group_id = %s AND invitee_user_id = %s AND status = 'pending'",
                    (group_id, user_id),
                )
                inv = cur.fetchone()
                if g["visibility"] == "public" or inv:
                    cur.execute(
                        "INSERT INTO group_members (group_id, user_id, role, last_read_at) VALUES (%s, %s, 'member', NOW()) ON CONFLICT DO NOTHING",
                        (group_id, user_id),
                    )
                    if inv:
                        cur.execute(
                            "UPDATE group_invitations SET status = 'accepted', responded_at = NOW() WHERE id = %s",
                            (int(inv["id"]),),
                        )
                    conn.commit()
                    return {"status": "joined", "group_id": group_id}, []

                # Private group without invite -> create join request
                cur.execute(
                    "SELECT id FROM group_join_requests WHERE group_id = %s AND user_id = %s AND status = 'pending'",
                    (group_id, user_id),
                )
                if cur.fetchone():
                    return {"status": "request_already_pending", "group_id": group_id}, []

                cur.execute(
                    """
                    INSERT INTO group_join_requests (group_id, user_id, note, status)
                    VALUES (%s, %s, %s, 'pending')
                    RETURNING id
                    """,
                    (group_id, user_id, note.strip()[:300] if note and note.strip() else None),
                )
                req_id = int(cur.fetchone()["id"])
                cur.execute("SELECT full_name FROM user_profiles WHERE user_id = %s", (user_id,))
                u = cur.fetchone()
                uname = u["full_name"] if u else "A researcher"

                cur.execute(
                    "SELECT user_id FROM group_members WHERE group_id = %s AND role IN ('owner', 'admin')",
                    (group_id,),
                )
                for adm in cur.fetchall():
                    n = self._create_notification(
                        cur,
                        user_id=str(adm["user_id"]),
                        actor_user_id=user_id,
                        notif_type="group_join_request",
                        title=f"{uname} requested to join {g['name']}",
                        body=(note or "Pending group membership request")[:200],
                        link_path=f"/groups?group={group_id}",
                        metadata={"group_id": group_id, "request_id": req_id},
                        dedup_key=f"gjr:{group_id}:{user_id}",
                    )
                    if n:
                        notifs.append(n)
            conn.commit()
        return {"status": "requested", "group_id": group_id}, notifs

    def invite_to_group(
        self,
        *,
        group_id: int,
        inviter_user_id: str,
        invitee_user_id: str,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, name FROM groups WHERE id = %s", (group_id,))
                g = cur.fetchone()
                if not g:
                    raise LookupError("Group not found.")
                role = self._get_group_member_role(cur, group_id, inviter_user_id)
                if role not in {"owner", "admin"}:
                    raise PermissionError("Only group owners or admins can invite members.")
                if self._get_group_member_role(cur, group_id, invitee_user_id) is not None:
                    raise ValueError("Researcher is already a member of this group.")
                cur.execute("SELECT full_name FROM user_profiles WHERE user_id = %s", (invitee_user_id,))
                if not cur.fetchone():
                    raise LookupError("Invited researcher not found.")
                vb, ib = self._block_state(cur, inviter_user_id, invitee_user_id)
                if vb or ib:
                    raise PermissionError("Cannot invite researcher due to block settings.")

                cur.execute(
                    "SELECT id FROM group_invitations WHERE group_id = %s AND invitee_user_id = %s AND status = 'pending'",
                    (group_id, invitee_user_id),
                )
                if cur.fetchone():
                    raise ValueError("An invitation is already pending for this researcher.")

                cur.execute(
                    """
                    INSERT INTO group_invitations (group_id, inviter_user_id, invitee_user_id, status)
                    VALUES (%s, %s, %s, 'pending')
                    RETURNING id, created_at
                    """,
                    (group_id, inviter_user_id, invitee_user_id),
                )
                inv = cur.fetchone()
                cur.execute("SELECT full_name FROM user_profiles WHERE user_id = %s", (inviter_user_id,))
                inviter_name = (cur.fetchone() or {}).get("full_name") or "Group admin"
                notif = self._create_notification(
                    cur,
                    user_id=invitee_user_id,
                    actor_user_id=inviter_user_id,
                    notif_type="group_invite",
                    title=f"{inviter_name} invited you to {g['name']}",
                    body="Open Research Groups to accept or decline.",
                    link_path=f"/groups?group={group_id}",
                    metadata={"group_id": group_id, "invitation_id": int(inv["id"])},
                    dedup_key=f"ginv:{group_id}:{invitee_user_id}",
                )
            conn.commit()
        return {"id": int(inv["id"]), "group_id": group_id, "invitee_user_id": invitee_user_id, "status": "pending"}, notif

    def respond_group_invitation(self, *, group_id: int, invitation_id: int, user_id: str, accept: bool) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM group_invitations WHERE id = %s AND group_id = %s", (invitation_id, group_id))
                inv = cur.fetchone()
                if not inv:
                    raise LookupError("Group invitation not found.")
                if inv["invitee_user_id"] != user_id:
                    raise PermissionError("Only the invited user can respond to this invitation.")
                if inv["status"] != "pending":
                    raise ValueError(f"Invitation already {inv['status']}.")
                new_status = "accepted" if accept else "declined"
                cur.execute(
                    "UPDATE group_invitations SET status = %s, responded_at = NOW() WHERE id = %s",
                    (new_status, invitation_id),
                )
                if accept:
                    cur.execute(
                        "INSERT INTO group_members (group_id, user_id, role, last_read_at) VALUES (%s, %s, 'member', NOW()) ON CONFLICT DO NOTHING",
                        (group_id, user_id),
                    )
            conn.commit()
        return {"status": new_status, "group_id": group_id}

    def review_join_request(
        self,
        *,
        group_id: int,
        request_id: int,
        reviewer_user_id: str,
        approve: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                role = self._get_group_member_role(cur, group_id, reviewer_user_id)
                if role not in {"owner", "admin"}:
                    raise PermissionError("Only group owners or admins can approve or reject join requests.")
                cur.execute("SELECT * FROM group_join_requests WHERE id = %s AND group_id = %s", (request_id, group_id))
                jr = cur.fetchone()
                if not jr:
                    raise LookupError("Join request not found.")
                if jr["status"] != "pending":
                    raise ValueError(f"Join request is already {jr['status']}.")
                new_status = "approved" if approve else "rejected"
                cur.execute(
                    """
                    UPDATE group_join_requests
                    SET status = %s, reviewed_by_user_id = %s, reviewed_at = NOW()
                    WHERE id = %s
                    """,
                    (new_status, reviewer_user_id, request_id),
                )
                notif = None
                if approve:
                    cur.execute(
                        "INSERT INTO group_members (group_id, user_id, role, last_read_at) VALUES (%s, %s, 'member', NOW()) ON CONFLICT DO NOTHING",
                        (group_id, jr["user_id"]),
                    )
                    cur.execute("SELECT name FROM groups WHERE id = %s", (group_id,))
                    gname = (cur.fetchone() or {}).get("name") or "Research Group"
                    notif = self._create_notification(
                        cur,
                        user_id=jr["user_id"],
                        actor_user_id=reviewer_user_id,
                        notif_type="group_join_approved",
                        title=f"Your request to join {gname} was approved",
                        body="You can now participate in group chat and shared papers.",
                        link_path=f"/groups?group={group_id}",
                        metadata={"group_id": group_id},
                        dedup_key=f"gjr_acc:{request_id}",
                    )
            conn.commit()
        return {"id": request_id, "group_id": group_id, "status": new_status}, notif

    def leave_group(self, *, group_id: int, user_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                role = self._get_group_member_role(cur, group_id, user_id)
                if role is None:
                    raise LookupError("You are not a member of this group.")
                if role == "owner":
                    raise ValueError("Group owners must transfer ownership before leaving, or delete the group.")
                cur.execute("DELETE FROM group_members WHERE group_id = %s AND user_id = %s", (group_id, user_id))
            conn.commit()
        return {"status": "left", "group_id": group_id}

    def remove_group_member(self, *, group_id: int, actor_user_id: str, target_user_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                actor_role = self._get_group_member_role(cur, group_id, actor_user_id)
                target_role = self._get_group_member_role(cur, group_id, target_user_id)
                if actor_role not in {"owner", "admin"}:
                    raise PermissionError("Only group owners or admins can remove members.")
                if target_role is None:
                    raise LookupError("Target user is not a member of this group.")
                if target_role == "owner":
                    raise PermissionError("Cannot remove the group owner.")
                if actor_role == "admin" and target_role == "admin":
                    raise PermissionError("Only the group owner can remove another admin.")
                cur.execute("DELETE FROM group_members WHERE group_id = %s AND user_id = %s", (group_id, target_user_id))
            conn.commit()
        return {"status": "removed", "group_id": group_id, "user_id": target_user_id}

    def update_member_role(self, *, group_id: int, owner_user_id: str, target_user_id: str, role: str) -> dict[str, Any]:
        if role not in {"admin", "member"}:
            raise ValueError("Role must be 'admin' or 'member'.")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT owner_user_id FROM groups WHERE id = %s", (group_id,))
                g = cur.fetchone()
                if not g:
                    raise LookupError("Group not found.")
                if g["owner_user_id"] != owner_user_id:
                    raise PermissionError("Only the group owner can assign admin roles.")
                if target_user_id == owner_user_id:
                    raise ValueError("Owner role cannot be changed directly; use ownership transfer.")
                cur.execute(
                    "UPDATE group_members SET role = %s WHERE group_id = %s AND user_id = %s",
                    (role, group_id, target_user_id),
                )
                if cur.rowcount == 0:
                    raise LookupError("Target member not found in group.")
            conn.commit()
        return {"group_id": group_id, "user_id": target_user_id, "role": role}

    def transfer_group_ownership(self, *, group_id: int, current_owner_id: str, new_owner_id: str) -> dict[str, Any]:
        if current_owner_id == new_owner_id:
            raise ValueError("Already the group owner.")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT owner_user_id FROM groups WHERE id = %s", (group_id,))
                g = cur.fetchone()
                if not g:
                    raise LookupError("Group not found.")
                if g["owner_user_id"] != current_owner_id:
                    raise PermissionError("Only the current group owner can transfer ownership.")
                if self._get_group_member_role(cur, group_id, new_owner_id) is None:
                    raise ValueError("New owner must already be a member of the group.")
                cur.execute("UPDATE groups SET owner_user_id = %s, updated_at = NOW() WHERE id = %s", (new_owner_id, group_id))
                cur.execute("UPDATE group_members SET role = 'owner' WHERE group_id = %s AND user_id = %s", (group_id, new_owner_id))
                cur.execute("UPDATE group_members SET role = 'admin' WHERE group_id = %s AND user_id = %s", (group_id, current_owner_id))
            conn.commit()
        return {"group_id": group_id, "owner_user_id": new_owner_id}

    def delete_group(self, *, group_id: int, owner_user_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT owner_user_id FROM groups WHERE id = %s", (group_id,))
                g = cur.fetchone()
                if not g:
                    raise LookupError("Group not found.")
                if g["owner_user_id"] != owner_user_id:
                    raise PermissionError("Only the group owner can delete the group.")
                cur.execute("DELETE FROM groups WHERE id = %s", (group_id,))
            conn.commit()
        return {"status": "deleted", "group_id": group_id}

    def list_group_messages(
        self,
        *,
        group_id: int,
        user_id: str,
        limit: int = 80,
        after_id: int | None = None,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT visibility FROM groups WHERE id = %s", (group_id,))
                g = cur.fetchone()
                if not g:
                    raise LookupError("Group not found.")
                role = self._get_group_member_role(cur, group_id, user_id)
                if role is None:
                    raise PermissionError("Only members of this group can read group chat messages.")

                params: list[Any] = [group_id]
                after_sql = ""
                if after_id is not None:
                    after_sql = " AND gm.id > %s"
                    params.append(int(after_id))
                params.append(limit)
                cur.execute(
                    f"""
                    SELECT gm.*, u.full_name AS sender_name, u.avatar_url AS sender_avatar_url,
                           u.department AS sender_department
                    FROM group_messages gm
                    INNER JOIN user_profiles u ON u.user_id = gm.sender_user_id
                    WHERE gm.group_id = %s {after_sql}
                    ORDER BY gm.id DESC
                    LIMIT %s
                    """,
                    tuple(params),
                )
                rows = list(reversed(list(cur.fetchall())))
                cur.execute("UPDATE group_members SET last_read_at = NOW() WHERE group_id = %s AND user_id = %s", (group_id, user_id))
                out = []
                msg_ids = [int(r["id"]) for r in rows]
                atts_by_gm: dict[int, list[dict[str, Any]]] = {}
                if msg_ids:
                    cur.execute(
                        "SELECT id, group_message_id, file_name, mime_type, size_bytes FROM message_attachments WHERE group_message_id = ANY(%s)",
                        (msg_ids,),
                    )
                    for a in cur.fetchall():
                        atts_by_gm.setdefault(int(a["group_message_id"]), []).append(
                            {
                                "id": int(a["id"]),
                                "file_name": a["file_name"],
                                "mime_type": a["mime_type"],
                                "size_bytes": int(a["size_bytes"]),
                                "url": f"/api/messages/attachments/{int(a['id'])}",
                            }
                        )
                for r in rows:
                    out.append(
                        {
                            "id": int(r["id"]),
                            "group_id": int(r["group_id"]),
                            "sender_user_id": r["sender_user_id"],
                            "sender_name": r.get("sender_name"),
                            "sender_avatar_url": r.get("sender_avatar_url"),
                            "sender_department": r.get("sender_department"),
                            "client_msg_id": r.get("client_msg_id"),
                            "content_type": r["content_type"],
                            "body": r["body"],
                            "shared_payload": dict(r.get("shared_payload") or {}),
                            "attachments": atts_by_gm.get(int(r["id"]), []),
                            "parent_message_id": r.get("parent_message_id"),
                            "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
                        }
                    )
                conn.commit()
                return out

    def send_group_message(
        self,
        *,
        group_id: int,
        sender_user_id: str,
        body: str,
        content_type: str = "text",
        shared_payload: dict[str, Any] | None = None,
        client_msg_id: str | None = None,
        parent_message_id: int | None = None,
        attachment: dict[str, Any] | None = None,
        suppress_notification: bool = False,
    ) -> tuple[dict[str, Any], list[str], list[dict[str, Any]], bool]:
        clean_type = content_type if content_type in ALLOWED_MESSAGE_CONTENT_TYPES else "text"
        clean_body = (body or "").strip()
        if not clean_body and not shared_payload and not attachment:
            raise ValueError("Group message cannot be empty.")

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT name FROM groups WHERE id = %s", (group_id,))
                g = cur.fetchone()
                if not g:
                    raise LookupError("Group not found.")
                if self._get_group_member_role(cur, group_id, sender_user_id) is None:
                    raise PermissionError("Only group members can post messages.")

                validated_payload = self._validate_shared_paper_reference(
                    cur,
                    sender_user_id=sender_user_id,
                    content_type=clean_type,
                    shared_payload=shared_payload or {},
                )

                cur.execute("SELECT user_id FROM group_members WHERE group_id = %s AND user_id <> %s", (group_id, sender_user_id))
                other_members = [str(r["user_id"]) for r in cur.fetchall()]

                clean_cid = client_msg_id.strip()[:120] if client_msg_id and client_msg_id.strip() else None
                if clean_cid:
                    cur.execute(
                        """
                        INSERT INTO group_messages
                            (group_id, sender_user_id, client_msg_id, content_type, body, shared_payload, parent_message_id)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (group_id, sender_user_id, client_msg_id) DO NOTHING
                        RETURNING *
                        """,
                        (group_id, sender_user_id, clean_cid, clean_type, clean_body, Jsonb(validated_payload), parent_message_id),
                    )
                    inserted = cur.fetchone()
                    if not inserted:
                        cur.execute(
                            """
                            SELECT gm.*, u.full_name AS sender_name, u.avatar_url AS sender_avatar_url, u.department AS sender_department
                            FROM group_messages gm
                            INNER JOIN user_profiles u ON u.user_id = gm.sender_user_id
                            WHERE gm.group_id = %s AND gm.sender_user_id = %s AND gm.client_msg_id = %s
                            """,
                            (group_id, sender_user_id, clean_cid),
                        )
                        existing = cur.fetchone()
                        assert existing is not None
                        msg_dict = dict(existing)
                        msg_dict["attachments"] = []
                        msg_dict["created_at"] = msg_dict["created_at"].isoformat() if msg_dict.get("created_at") else None
                        return msg_dict, other_members, [], True
                else:
                    cur.execute(
                        """
                        INSERT INTO group_messages
                            (group_id, sender_user_id, client_msg_id, content_type, body, shared_payload, parent_message_id)
                        VALUES (%s, %s, NULL, %s, %s, %s, %s)
                        RETURNING *
                        """,
                        (group_id, sender_user_id, clean_type, clean_body, Jsonb(validated_payload), parent_message_id),
                    )
                    inserted = cur.fetchone()

                assert inserted is not None
                gmsg_id = int(inserted["id"])
                atts = []
                if attachment:
                    cur.execute(
                        """
                        INSERT INTO message_attachments
                            (group_message_id, uploader_user_id, file_name, stored_path, mime_type, size_bytes)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        RETURNING id
                        """,
                        (
                            gmsg_id,
                            sender_user_id,
                            attachment["file_name"],
                            attachment["stored_path"],
                            attachment["mime_type"],
                            int(attachment["size_bytes"]),
                        ),
                    )
                    att_id = int(cur.fetchone()["id"])
                    atts.append(
                        {
                            "id": att_id,
                            "file_name": attachment["file_name"],
                            "mime_type": attachment["mime_type"],
                            "size_bytes": int(attachment["size_bytes"]),
                            "url": f"/api/messages/attachments/{att_id}",
                        }
                    )

                cur.execute("UPDATE groups SET updated_at = NOW() WHERE id = %s", (group_id,))
                cur.execute("UPDATE group_members SET last_read_at = NOW() WHERE group_id = %s AND user_id = %s", (group_id, sender_user_id))
                cur.execute("SELECT full_name, avatar_url, department FROM user_profiles WHERE user_id = %s", (sender_user_id,))
                sp = cur.fetchone()
                sender_name = sp["full_name"] if sp else "Member"

                notifs: list[dict[str, Any]] = []
                if not suppress_notification:
                    # Detect @mentions matching member email prefix, university_id, or compact name
                    mentions_tokens = {m.lower() for m in re.findall(r"@([A-Za-z0-9._-]{2,40})", clean_body)}
                    mentioned_uids: set[str] = set()
                    if mentions_tokens and other_members:
                        cur.execute(
                            """
                            SELECT user_id, email, university_id, full_name
                            FROM user_profiles
                            WHERE user_id = ANY(%s)
                            """,
                            (other_members,),
                        )
                        for mrow in cur.fetchall():
                            handle_email = str(mrow["email"]).split("@")[0].lower()
                            handle_uid = str(mrow.get("university_id") or "").lower()
                            handle_name = re.sub(r"\s+", "", str(mrow["full_name"] or "")).lower()
                            if mentions_tokens & {handle_email, handle_uid, handle_name}:
                                mentioned_uids.add(str(mrow["user_id"]))

                    notif_type = "group_resource" if clean_type != "text" else "group_message"
                    for uid in other_members:
                        is_mention = uid in mentioned_uids
                        n = self._create_notification(
                            cur,
                            user_id=uid,
                            actor_user_id=sender_user_id,
                            notif_type="mention" if is_mention else notif_type,
                            title=(
                                f"{sender_name} mentioned you in {g['name']}"
                                if is_mention
                                else f"{sender_name} in {g['name']}"
                            ),
                            body=(clean_body or f"Shared a {clean_type.replace('_', ' ')}")[:180],
                            link_path=f"/groups?group={group_id}",
                            metadata={"group_id": group_id, "group_message_id": gmsg_id},
                            dedup_key=f"gmsg:{gmsg_id}:{uid}",
                        )
                        if n:
                            notifs.append(n)

                msg_out = {
                    "id": gmsg_id,
                    "group_id": group_id,
                    "sender_user_id": sender_user_id,
                    "sender_name": sender_name,
                    "sender_avatar_url": sp["avatar_url"] if sp else None,
                    "sender_department": sp["department"] if sp else None,
                    "client_msg_id": inserted.get("client_msg_id"),
                    "content_type": clean_type,
                    "body": clean_body,
                    "shared_payload": validated_payload,
                    "attachments": atts,
                    "parent_message_id": parent_message_id,
                    "created_at": inserted["created_at"].isoformat() if inserted.get("created_at") else None,
                }
            conn.commit()
        return msg_out, other_members, notifs, False

    # ── Feature 5: Internal Content Sharing ───────────────────────────────────

    def create_shares(
        self,
        *,
        sender_user_id: str,
        content_type: str,
        content_id: str | None = None,
        target_type: str,
        recipient_user_ids: list[str] | None = None,
        conversation_id: int | None = None,
        group_id: int | None = None,
        note: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_ctype = content_type if content_type in ALLOWED_SHARE_CONTENT_TYPES else "link"
        clean_ttype = target_type if target_type in ALLOWED_SHARE_TARGET_TYPES else "copy_link"
        clean_note = (note or "").strip()[:500] or None

        with self._connect() as conn:
            with conn.cursor() as cur:
                validated = self._validate_shared_paper_reference(
                    cur,
                    sender_user_id=sender_user_id,
                    content_type=clean_ctype,
                    shared_payload=payload or {},
                )
                if clean_ctype == "post" and content_id and str(content_id).isdigit():
                    cur.execute("UPDATE university_posts SET share_count = share_count + 1 WHERE id = %s", (int(content_id),))

                cur.execute("SELECT full_name FROM user_profiles WHERE user_id = %s", (sender_user_id,))
                sender_name = (cur.fetchone() or {}).get("full_name") or "A researcher"
                title_str = str(validated.get("title") or clean_ctype.replace("_", " ").title())

                created_shares: list[dict[str, Any]] = []
                dm_events: list[dict[str, Any]] = []
                group_events: list[dict[str, Any]] = []
                notif_events: list[dict[str, Any]] = []

                if clean_ttype == "copy_link":
                    cur.execute(
                        """
                        INSERT INTO content_shares
                            (sender_user_id, content_type, content_id, target_type, note, payload)
                        VALUES (%s, %s, %s, 'copy_link', %s, %s)
                        RETURNING *
                        """,
                        (sender_user_id, clean_ctype, content_id, clean_note, Jsonb(validated)),
                    )
                    created_shares.append(dict(cur.fetchone()))

                elif clean_ttype in {"group", "group_discussion"}:
                    if not group_id:
                        raise ValueError("group_id is required when sharing to a research group.")
                    cur.execute("SELECT name FROM groups WHERE id = %s", (group_id,))
                    g = cur.fetchone()
                    if not g:
                        raise LookupError("Target group not found.")
                    if self._get_group_member_role(cur, group_id, sender_user_id) is None:
                        raise PermissionError("Only group members can share content to this group.")
                    cur.execute(
                        """
                        INSERT INTO content_shares
                            (sender_user_id, content_type, content_id, target_type, group_id, note, payload)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        RETURNING *
                        """,
                        (sender_user_id, clean_ctype, content_id, clean_ttype, group_id, clean_note, Jsonb(validated)),
                    )
                    created_shares.append(dict(cur.fetchone()))
                    conn.commit()
                    msg_body = clean_note or f"Shared {title_str}"
                    gmsg, other_uids, g_notifs, _ = self.send_group_message(
                        group_id=group_id,
                        sender_user_id=sender_user_id,
                        body=msg_body,
                        content_type=clean_ctype,
                        shared_payload=validated,
                    )
                    group_events.append({"message": gmsg, "recipients": other_uids})
                    notif_events.extend(g_notifs)
                    return {
                        "shares": created_shares,
                        "dm_events": dm_events,
                        "group_events": group_events,
                        "notifications": notif_events,
                    }

                elif clean_ttype == "conversation":
                    if not conversation_id:
                        raise ValueError("conversation_id is required.")
                    cur.execute(
                        "SELECT 1 FROM conversation_participants WHERE conversation_id = %s AND user_id = %s",
                        (conversation_id, sender_user_id),
                    )
                    if not cur.fetchone():
                        raise PermissionError("You are not a participant in this conversation.")
                    cur.execute(
                        "SELECT user_id FROM conversation_participants WHERE conversation_id = %s AND user_id <> %s LIMIT 1",
                        (conversation_id, sender_user_id),
                    )
                    peer = cur.fetchone()
                    peer_uid = peer["user_id"] if peer else None
                    cur.execute(
                        """
                        INSERT INTO content_shares
                            (sender_user_id, content_type, content_id, target_type, recipient_user_id, conversation_id, note, payload)
                        VALUES (%s, %s, %s, 'conversation', %s, %s, %s, %s)
                        RETURNING *
                        """,
                        (sender_user_id, clean_ctype, content_id, peer_uid, conversation_id, clean_note, Jsonb(validated)),
                    )
                    created_shares.append(dict(cur.fetchone()))
                    conn.commit()
                    msg, peer_ids, n, _ = self.send_direct_message(
                        conversation_id=conversation_id,
                        sender_user_id=sender_user_id,
                        body=clean_note or f"Shared {title_str}",
                        content_type=clean_ctype,
                        shared_payload=validated,
                    )
                    dm_events.append({"message": msg, "recipients": peer_ids})
                    if n:
                        notif_events.append(n)
                    return {
                        "shares": created_shares,
                        "dm_events": dm_events,
                        "group_events": group_events,
                        "notifications": notif_events,
                    }

                else:  # target_type == "friend" (1 or multiple recipients)
                    targets = [str(u).strip() for u in (recipient_user_ids or []) if str(u).strip() and str(u).strip() != sender_user_id]
                    if not targets:
                        raise ValueError("Select at least one friend or researcher to share with.")
                    conn.commit()
                    for rid in dict.fromkeys(targets):
                        conv = self.start_or_get_conversation(user_id=sender_user_id, target_user_id=rid)
                        conv_id = int(conv["id"])
                        with self._connect() as conn2:
                            with conn2.cursor() as cur2:
                                cur2.execute(
                                    """
                                    INSERT INTO content_shares
                                        (sender_user_id, content_type, content_id, target_type, recipient_user_id, conversation_id, note, payload)
                                    VALUES (%s, %s, %s, 'friend', %s, %s, %s, %s)
                                    RETURNING *
                                    """,
                                    (sender_user_id, clean_ctype, content_id, rid, conv_id, clean_note, Jsonb(validated)),
                                )
                                srow = dict(cur2.fetchone())
                                created_shares.append(srow)
                                sn = self._create_notification(
                                    cur2,
                                    user_id=rid,
                                    actor_user_id=sender_user_id,
                                    notif_type="content_shared",
                                    title=f"{sender_name} shared {title_str[:90]} with you",
                                    body=(clean_note or title_str)[:180],
                                    link_path=f"/messages?conversation={conv_id}",
                                    metadata={"share_id": int(srow["id"]), "content_type": clean_ctype, "conversation_id": conv_id},
                                    dedup_key=f"share:{int(srow['id'])}",
                                )
                                if sn:
                                    notif_events.append(sn)
                            conn2.commit()
                        msg, peer_ids, _, _ = self.send_direct_message(
                            conversation_id=conv_id,
                            sender_user_id=sender_user_id,
                            body=clean_note or f"Shared {title_str}",
                            content_type=clean_ctype,
                            shared_payload=validated,
                            suppress_notification=True,
                        )
                        dm_events.append({"message": msg, "recipients": peer_ids})
                    return {
                        "shares": created_shares,
                        "dm_events": dm_events,
                        "group_events": group_events,
                        "notifications": notif_events,
                    }

            conn.commit()
        return {
            "shares": created_shares,
            "dm_events": dm_events,
            "group_events": group_events,
            "notifications": notif_events,
        }

    def list_shares(self, *, user_id: str, direction: str = "received", limit: int = 50) -> list[dict[str, Any]]:
        col = "cs.recipient_user_id" if direction == "received" else "cs.sender_user_id"
        peer_col = "cs.sender_user_id" if direction == "received" else "COALESCE(cs.recipient_user_id, cs.sender_user_id)"
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT cs.*, u.full_name AS peer_name, u.department AS peer_department,
                           u.avatar_url AS peer_avatar_url, g.name AS group_name
                    FROM content_shares cs
                    LEFT JOIN user_profiles u ON u.user_id = {peer_col}
                    LEFT JOIN groups g ON g.id = cs.group_id
                    WHERE {col} = %s
                    ORDER BY cs.created_at DESC
                    LIMIT %s
                    """,
                    (user_id, limit),
                )
                rows = []
                for r in cur.fetchall():
                    d = dict(r)
                    d["created_at"] = d["created_at"].isoformat() if d.get("created_at") else None
                    rows.append(d)
                return rows

    # ── Feature 7: Persistent Notifications ───────────────────────────────────

    def list_notifications(
        self,
        *,
        user_id: str,
        unread_only: bool = False,
        limit: int = 40,
        offset: int = 0,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) AS cnt FROM notifications WHERE user_id = %s AND is_read = FALSE",
                    (user_id,),
                )
                unread_count = int(cur.fetchone()["cnt"])
                where = "user_id = %s" + (" AND is_read = FALSE" if unread_only else "")
                cur.execute(
                    f"""
                    SELECT n.*, u.full_name AS actor_name, u.avatar_url AS actor_avatar_url
                    FROM notifications n
                    LEFT JOIN user_profiles u ON u.user_id = n.actor_user_id
                    WHERE n.{where}
                    ORDER BY n.created_at DESC, n.id DESC
                    LIMIT %s OFFSET %s
                    """,
                    (user_id, limit, offset),
                )
                items = []
                for r in cur.fetchall():
                    ser = self._serialize_notification(dict(r))
                    ser["actor_name"] = r.get("actor_name")
                    ser["actor_avatar_url"] = r.get("actor_avatar_url")
                    items.append(ser)
                return {"unread_count": unread_count, "items": items}

    def mark_notification_read(self, *, user_id: str, notification_id: int) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE notifications
                    SET is_read = TRUE, read_at = COALESCE(read_at, NOW())
                    WHERE id = %s AND user_id = %s
                    RETURNING id
                    """,
                    (notification_id, user_id),
                )
                row = cur.fetchone()
                if not row:
                    raise LookupError("Notification not found.")
                cur.execute(
                    "SELECT COUNT(*) AS cnt FROM notifications WHERE user_id = %s AND is_read = FALSE",
                    (user_id,),
                )
                unread_count = int(cur.fetchone()["cnt"])
            conn.commit()
        return {"id": notification_id, "is_read": True, "unread_count": unread_count}

    def mark_all_notifications_read(self, *, user_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE notifications SET is_read = TRUE, read_at = NOW() WHERE user_id = %s AND is_read = FALSE",
                    (user_id,),
                )
                updated = cur.rowcount
            conn.commit()
        return {"marked_read": updated, "unread_count": 0}
