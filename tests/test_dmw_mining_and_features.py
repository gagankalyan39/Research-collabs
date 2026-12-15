"""Comprehensive test suite for DMW mining algorithms, ACL isolation, F1-F9 API & E2E flows, and Benchmark."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from typing import Any
import uuid

from fastapi.testclient import TestClient
import psycopg
import pytest

from research_pipeline.api.main import create_app
from research_pipeline.config import Settings
from research_pipeline.mining.citation_graph import compute_citation_pagerank
from research_pipeline.mining.dedup_and_entities import deduplicate_catalog_records, resolve_author_entities
from research_pipeline.mining.recommendations import compute_cosave_associations
from research_pipeline.mining.trends_and_monitoring import (
    detect_spam_accounts_and_posts,
    detect_topic_spikes_from_events,
)


class _DummyEmbedder:
    def embed_query(self, text: str) -> list[float]:
        return [0.05] * 384

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[0.05] * 384 for _ in texts]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [[0.05] * 384 for _ in texts]


class _LocalRoleStubStore:
    def __init__(self) -> None:
        self.users: dict[str, dict[str, Any]] = {}
        self.sessions: dict[str, str] = {}

    def ensure_schema(self) -> None:
        return None

    def get_stats(self) -> dict[str, Any]:
        return {"paper_count": 0, "passage_count": 0, "by_source": {}}

    def get_user_auth_by_email(self, email: str):
        for u in self.users.values():
            if u["email"] == email:
                return u
        return None

    def create_local_user(self, *, user_id: str, email: str, password_hash: str, full_name: str, role: str = "student", department: str | None = None, **kwargs):
        row = {
            "user_id": user_id,
            "email": email,
            "password_hash": password_hash,
            "full_name": full_name,
            "role": role,
            "department": department or "CSE",
            "interests": [],
            "onboarding_completed": False,
        }
        self.users[user_id] = row
        return dict(row)

    def create_session(self, user_id: str, token_hash: str, ttl_days: int = 30) -> None:
        self.sessions[token_hash] = user_id

    def get_user_by_session_token_hash(self, token_hash: str):
        uid = self.sessions.get(token_hash)
        return dict(self.users[uid]) if uid and uid in self.users else None


def test_deduplication_minhash_lsh_and_identifiers() -> None:
    records = [
        {
            "record_id": "oa_1",
            "source": "openalex",
            "title": "Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks",
            "authors": ["Patrick Lewis", "Ethan Perez"],
            "abstract": "Large pre-trained language models combined with dense non-parametric retrieval memory.",
            "doi": "10.48550/arXiv.2005.11401",
            "arxiv_id": "2005.11401",
            "openalex_id": "W3028",
        },
        {
            "record_id": "ax_1",
            "source": "arxiv",
            "title": "Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks [Preprint]",
            "authors": ["Patrick Lewis", "Ethan Perez"],
            "abstract": "Large pre-trained language models combined with dense non-parametric retrieval memory.",
            "doi": None,
            "arxiv_id": "2005.11401",
            "openalex_id": None,
        },
        {
            "record_id": "s2_1",
            "source": "semantic_scholar",
            "title": "retrieval augmented generation for knowledge intensive nlp tasks",
            "authors": ["Patrick Lewis"],
            "abstract": "Large pre-trained language models combined with dense retrieval memory.",
            "doi": None,
            "arxiv_id": None,
            "openalex_id": None,
        },
        {
            "record_id": "distinct_2",
            "source": "openalex",
            "title": "FastSLAM 2.0: An Improved Particle Filtering Algorithm for Simultaneous Localization and Mapping",
            "authors": ["Michael Montemerlo", "Sebastian Thrun"],
            "abstract": "Robotics landmark mapping and probabilistic localization via Rao-Blackwellized particle filters.",
            "doi": "10.1000/fastslam",
            "arxiv_id": None,
            "openalex_id": "W9999",
        },
    ]

    clusters, link_map, pairs = deduplicate_catalog_records(records)
    assert link_map["oa_1"][0] == link_map["ax_1"][0]
    assert link_map["oa_1"][0] == link_map["s2_1"][0]
    assert link_map["distinct_2"][0] != link_map["oa_1"][0]
    assert len(clusters) == 2

    merged_rag = next(c for c in clusters if "oa_1" in c["member_record_ids"])
    assert set(merged_rag["sources"]) == {"openalex", "arxiv", "semantic_scholar"}
    assert len(pairs) >= 2


def test_author_entity_resolution_handles_variants_without_false_merges() -> None:
    mentions = [
        {"mention_uid": "m1", "paper_sha256": "p_rag", "observed_name": "Kavya Menon", "source": "openalex"},
        {"mention_uid": "m2", "paper_sha256": "p_rag", "observed_name": "K. Menon", "source": "arxiv"},
        {"mention_uid": "m3", "paper_sha256": "p_rag", "observed_name": "Menon, Kavya", "source": "semantic_scholar"},
        {"mention_uid": "m4", "paper_sha256": "p_ai", "observed_name": "Ananya Sharma", "source": "openalex"},
        {"mention_uid": "m5", "paper_sha256": "p_bio", "observed_name": "Bikram Sharma", "source": "arxiv"},
        {"mention_uid": "m6", "paper_sha256": "p_db", "observed_name": "R. K. Verma", "source": "openalex"},
        {"mention_uid": "m7", "paper_sha256": "p_cyb", "observed_name": "R. P. Verma", "source": "arxiv"},
    ]
    entities = resolve_author_entities(mentions)
    menon_clusters = [e for e in entities if any("Menon" in v for v in e["variant_names"])]
    assert len(menon_clusters) == 1
    assert set(menon_clusters[0]["variant_names"]) == {"Kavya Menon", "K. Menon", "Menon, Kavya"}

    sharma_clusters = [e for e in entities if any("Sharma" in v for v in e["variant_names"])]
    assert len(sharma_clusters) == 2

    verma_clusters = [e for e in entities if any("Verma" in v for v in e["variant_names"])]
    assert len(verma_clusters) == 2


def test_citation_pagerank_boosts_highly_cited_nodes() -> None:
    papers = [
        {"id": 1, "openalex_id": "W1"},
        {"id": 2, "openalex_id": "W2"},
        {"id": 3, "openalex_id": "W3"},
        {"id": 4, "openalex_id": "W4"},
    ]
    edges = [
        {"citing_openalex_id": "W2", "cited_openalex_id": "W1", "citing_paper_id": 2, "cited_paper_id": 1},
        {"citing_openalex_id": "W3", "cited_openalex_id": "W1", "citing_paper_id": 3, "cited_paper_id": 1},
        {"citing_openalex_id": "W4", "cited_openalex_id": "W1", "citing_paper_id": 4, "cited_paper_id": 1},
        {"citing_openalex_id": "W4", "cited_openalex_id": "W2", "citing_paper_id": 4, "cited_paper_id": 2},
    ]
    metrics = compute_citation_pagerank(papers, edges)
    by_id = {m["paper_id"]: m for m in metrics}
    assert by_id[1]["pagerank"] > by_id[2]["pagerank"] > by_id[4]["pagerank"]
    assert by_id[1]["in_degree"] == 3


def test_fpgrowth_and_item_cf_cosave_associations() -> None:
    transactions = [
        [10, 20, 30],
        [10, 20],
        [10, 20],
        [40, 50],
    ]
    assocs = compute_cosave_associations(transactions, min_support=0.25)
    pairs = {(a["source_paper_id"], a["target_paper_id"]): a for a in assocs}
    assert (10, 20) in pairs
    assert pairs[(10, 20)]["co_count"] == 3
    assert pairs[(10, 20)]["jaccard_cf"] == 1.0


def test_sliding_window_spike_detection_vs_always_popular_topic() -> None:
    now = datetime(2026, 11, 27, tzinfo=timezone.utc)
    events: list[dict[str, Any]] = []
    for d in range(60):
        ts = now - timedelta(days=d)
        for _ in range(8):
            events.append({"topic": "machine learning", "department": "CSE", "created_at": ts})

    for d in range(5, 60):
        events.append({"topic": "minhash deduplication", "department": "DMW", "created_at": now - timedelta(days=d)})
    for d in range(4):
        ts = now - timedelta(days=d)
        for _ in range(22):
            events.append({"topic": "minhash deduplication", "department": "DMW", "created_at": ts})

    res = detect_topic_spikes_from_events(events, window_days=7)
    spike_topics = {ep["topic"] for ep in res["spike_episodes"]}
    assert "minhash deduplication" in spike_topics
    assert "machine learning" not in spike_topics


def test_explainable_spam_account_and_duplicate_post_detection() -> None:
    now = datetime(2026, 11, 27, tzinfo=timezone.utc)
    members = [
        {"id": 1, "name": "Spam Account", "email": "promo1@xyzuniversity.edu.in", "role": "student", "department": "CSE"},
        {"id": 2, "name": "Dr. Kavya Menon", "email": "kavya@xyzuniversity.edu.in", "role": "faculty", "department": "CSE"},
    ]
    spam_body = "URGENT BUY EXAM DUMPS NOW CLICK HERE LIMITED TIME OFFER!"
    posts = [
        {
            "id": 100 + i,
            "author_id": 1,
            "title": spam_body[:40],
            "body": spam_body,
            "upvotes": 0,
            "created_at": now - timedelta(minutes=i * 3),
        }
        for i in range(10)
    ] + [
        {
            "id": 201,
            "author_id": 2,
            "title": "PostgreSQL + pgvector HNSW Recall Benchmark",
            "body": "Comparing ef_search=40 vs 100 on 33k academic passages.",
            "upvotes": 25,
            "created_at": now - timedelta(days=1),
        }
    ]
    alerts = detect_spam_accounts_and_posts(members, posts, follows=[], reports=[])
    flagged_members = {a["target_id"] for a in alerts if a["target_type"] == "member"}
    assert "1" in flagged_members
    assert "2" not in flagged_members


def test_admin_endpoints_reject_non_admin_with_403(tmp_path) -> None:
    store = _LocalRoleStubStore()
    cfg = Settings(
        data_dir=tmp_path / "data",
        papers_dir=tmp_path / "data" / "papers",
        library_inbox_dir=tmp_path / "data" / "library",
        auth_required=True,
    )
    app = create_app(cfg)
    app.state.ingest_pipeline.store = store
    app.state.ingest_pipeline.embedder = _DummyEmbedder()
    client = TestClient(app)

    student = client.post(
        "/auth/register",
        json={
            "email": "student.one@xyzuniversity.edu.in",
            "password": "password123",
            "full_name": "Student One",
            "role": "student",
            "department": "CSE",
        },
    )
    assert student.status_code == 200
    tok_student = student.json()["access_token"]

    admin = client.post(
        "/auth/register",
        json={
            "email": "dean.admin@xyzuniversity.edu.in",
            "password": "password123",
            "full_name": "Dean Admin",
            "role": "admin",
            "department": "DMW",
        },
    )
    assert admin.status_code == 200
    tok_admin = admin.json()["access_token"]

    student_uid = student.json()["profile"]["user_id"]
    for route in (
        "/admin/monitoring/alerts",
        "/admin/pipeline-health",
        "/admin/audit-logs",
        f"/admin/users/{student_uid}/profile",
        "/analytics/dashboard",
        "/analytics/drilldown",
        "/analytics/departments",
        "/analytics/trends",
        "/analytics/network",
        "/analytics/papers",
        "/analytics/papers/1",
        "/evaluation/reports",
        "/evaluation/run",
    ):
        assert client.get(route, headers={"Authorization": f"Bearer {tok_student}"}).status_code == 403
    assert client.post("/admin/monitoring/scan", headers={"Authorization": f"Bearer {tok_student}"}).status_code == 403
    assert client.post("/evaluation/run", headers={"Authorization": f"Bearer {tok_student}"}).status_code == 403
    assert (
        client.post(
            f"/admin/users/{student_uid}/role",
            headers={"Authorization": f"Bearer {tok_student}"},
            json={"role": "admin"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/admin/users/{student_uid}/block",
            headers={"Authorization": f"Bearer {tok_student}"},
            json={"blocked": True, "reason": "Unauthorized"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/admin/users/{student_uid}/revoke-sessions",
            headers={"Authorization": f"Bearer {tok_student}"},
        ).status_code
        == 403
    )
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {tok_admin}"}).json()["role"] == "admin"


def test_postgresql_end_to_end_f1_to_f9_workflows() -> None:
    """Live PostgreSQL integration test across F1, F2, F3, F5, F6, F7, F9 & ACL isolation (skipped only if PG unreachable)."""
    db_url = os.getenv("DATABASE_URL") or Settings().database_url
    try:
        with psycopg.connect(db_url, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT to_regclass('public.library_collections')")
                has_tbl = cur.fetchone()[0] is not None
                if not has_tbl:
                    pytest.skip("Migration 0002 tables not yet created in target PostgreSQL.")
    except Exception as exc:
        pytest.skip(f"Live PostgreSQL not reachable for integration test: {exc}")

    app = create_app(Settings())
    client = TestClient(app)
    suffix = uuid.uuid4().hex[:8]
    s_email = f"pytest.student.{suffix}@xyzuniversity.edu.in"
    a_email = f"pytest.admin.{suffix}@xyzuniversity.edu.in"
    created_post_id: int | None = None
    created_col_id: int | None = None
    created_saved_id: int | None = None
    student_uid: str | None = None
    admin_uid: str | None = None

    try:
        # F1: Register student & admin with links, follow topics
        rs = client.post(
            "/auth/register",
            json={
                "email": s_email,
                "password": "password123",
                "full_name": "Pytest Student",
                "role": "student",
                "department": "CSE",
                "homepage_url": "https://xyzuniversity.edu.in/~pyteststudent",
                "publications_url": "https://scholar.google.com/citations?user=pytest",
            },
        )
        assert rs.status_code == 200
        tok_s = rs.json()["access_token"]
        student_uid = rs.json()["profile"]["user_id"]
        hdr_s = {"Authorization": f"Bearer {tok_s}"}

        ra = client.post(
            "/auth/register",
            json={
                "email": a_email,
                "password": "password123",
                "full_name": "Pytest Admin",
                "role": "admin",
                "department": "DMW",
            },
        )
        assert ra.status_code == 200
        tok_a = ra.json()["access_token"]
        admin_uid = ra.json()["profile"]["user_id"]
        hdr_a = {"Authorization": f"Bearer {tok_a}"}

        # Follow topic
        ft = client.post("/users/me/topics/follow", headers=hdr_s, json={"topic": "minhash deduplication"})
        assert ft.status_code == 200
        assert any(t["topic"] == "minhash deduplication" for t in ft.json()["followed_topics"])

        # F2: Create persistent post with link_url
        cp = client.post(
            "/posts",
            headers=hdr_s,
            json={
                "title": f"Pytest MinHash Post {suffix}",
                "body": "Testing persistent links and threaded comments in PostgreSQL.",
                "department": "CSE",
                "tags": ["minhash deduplication", "dmw"],
                "link_url": "https://arxiv.org/abs/2005.11401",
            },
        )
        assert cp.status_code == 200
        created_post_id = cp.json()["id"]
        assert cp.json()["link_url"] == "https://arxiv.org/abs/2005.11401"

        # F3: Personal collection + save DOI/arXiv item + strict private note isolation
        cc = client.post(
            "/library/collections",
            headers=hdr_s,
            json={"name": f"My Reading List {suffix}", "description": "Private test collection"},
        )
        assert cc.status_code == 200
        created_col_id = cc.json()["id"]

        rc = client.put(
            f"/library/collections/{created_col_id}",
            headers=hdr_s,
            json={"name": f"Renamed Reading List {suffix}"},
        )
        assert rc.status_code == 200 and rc.json()["name"].startswith("Renamed")

        si = client.post(
            "/library/saved",
            headers=hdr_s,
            json={
                "item_type": "arxiv",
                "arxiv_id": "2005.11401",
                "title": "Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks",
                "collection_ids": [created_col_id],
                "private_notes": f"Secret student note {suffix}",
            },
        )
        assert si.status_code == 200
        created_saved_id = si.json()["saved_item_id"]

        # Test saving an actual public library paper_id + RSS + Evaluation
        docs_list = client.get("/documents?scope=library&limit=2", headers=hdr_s)
        assert docs_list.status_code == 200 and len(docs_list.json()) >= 1
        real_pid = int(docs_list.json()[0]["id"])
        saved_real = client.post(
            "/library/saved",
            headers=hdr_s,
            json={"item_type": "paper", "paper_id": real_pid, "private_notes": f"Paper note {suffix}"},
        )
        assert saved_real.status_code == 200
        assert client.delete(f"/library/saved/{saved_real.json()['saved_item_id']}", headers=hdr_s).status_code == 200

        rss_resp = client.get("/library/rss?limit=5", headers=hdr_s)
        assert rss_resp.status_code == 200

        # Admin / User B CANNOT see or edit Student A's collection or private saved item
        assert client.put(
            f"/library/saved/{created_saved_id}",
            headers=hdr_a,
            json={"private_notes": "Tampered"},
        ).status_code == 403
        assert client.delete(f"/library/collections/{created_col_id}", headers=hdr_a).status_code == 403
        shared_lib = client.get("/library/shared?q=Retrieval-Augmented", headers=hdr_a)
        assert shared_lib.status_code == 200
        for item in shared_lib.json():
            assert f"Secret student note {suffix}" not in str(item)
            assert all(c["id"] != created_col_id for c in (item.get("related_collections") or []))

        # F5: Single Unified Search returning 4 panels across all 3 modes
        for mode in ("hybrid", "keyword", "semantic"):
            sr = client.get(f"/search/unified?q=retrieval&mode={mode}&limit=5", headers=hdr_s)
            assert sr.status_code == 200
            panels = sr.json()["panels"]
            assert set(panels.keys()) == {"external", "library", "researchers", "posts"}

        # F6: Cold-start & Co-save recommendations
        rec_cold = client.get("/recommendations/papers?limit=6", headers=hdr_a)
        assert rec_cold.status_code == 200
        assert len(rec_cold.json()["items"]) >= 1

        # F7 & F9: Role guard + Admin Trend/Monitoring/Analytics Drill-Down
        assert client.get("/trends?window_days=7", headers=hdr_s).status_code == 200
        assert client.get("/admin/monitoring/alerts", headers=hdr_s).status_code == 403
        assert client.get("/analytics/dashboard", headers=hdr_s).status_code == 403

        alerts_admin = client.get("/admin/monitoring/alerts?limit=10", headers=hdr_a)
        assert alerts_admin.status_code == 200
        assert len(alerts_admin.json()) >= 1

        dash = client.get("/analytics/dashboard", headers=hdr_a)
        assert dash.status_code == 200
        dash_data = dash.json()
        assert dash_data["overview"]["total_members"] >= 50
        live = dash_data["live_platform_state"]
        assert live["summary"]["registered_accounts"] >= 2
        assert live["summary"]["active_sessions"] >= 2
        by_uid = {u["user_id"]: u for u in live["registered_users"]}
        assert student_uid in by_uid and admin_uid in by_uid
        assert client.post(f"/admin/users/{student_uid}/role", headers=hdr_s, json={"role": "admin"}).status_code == 403
        role_up = client.post(f"/admin/users/{student_uid}/role", headers=hdr_a, json={"role": "researcher"})
        assert role_up.status_code == 200 and role_up.json()["role"] == "researcher"
        assert client.post("/admin/users/nonexistent-user-id/role", headers=hdr_a, json={"role": "faculty"}).status_code == 404
        assert client.post(f"/admin/users/{student_uid}/role", headers=hdr_a, json={"role": "student"}).status_code == 200

        # Moderation: block, enforce 403 on session & login, verify telemetry, then unblock & restore
        assert client.post(f"/admin/users/{admin_uid}/block", headers=hdr_a, json={"blocked": True}).status_code == 400
        blk = client.post(f"/admin/users/{student_uid}/block", headers=hdr_a, json={"blocked": True, "reason": "Test suspension"})
        assert blk.status_code == 200 and blk.json()["is_blocked"] is True and blk.json()["revoked_sessions"] >= 1
        assert client.get("/auth/me", headers=hdr_s).status_code == 401
        blocked_login = client.post("/auth/login", json={"email": s_email, "password": "password123"})
        assert blocked_login.status_code == 403
        dash_blk = client.get("/analytics/dashboard", headers=hdr_a)
        assert dash_blk.status_code == 200
        blk_live = dash_blk.json()["live_platform_state"]
        assert blk_live["summary"]["blocked_accounts"] >= 1
        blk_row = next(u for u in blk_live["registered_users"] if u["user_id"] == student_uid)
        assert blk_row["is_blocked"] is True and blk_row["blocked_reason"] == "Test suspension"
        unblk = client.post(f"/admin/users/{student_uid}/block", headers=hdr_a, json={"blocked": False})
        assert unblk.status_code == 200 and unblk.json()["is_blocked"] is False
        restored_login = client.post("/auth/login", json={"email": s_email, "password": "password123"})
        assert restored_login.status_code == 200
        tok_s2 = restored_login.json()["access_token"]
        kick = client.post(f"/admin/users/{student_uid}/revoke-sessions", headers=hdr_a)
        assert kick.status_code == 200 and kick.json()["revoked_sessions"] >= 1
        assert client.get("/auth/me", headers={"Authorization": f"Bearer {tok_s2}"}).status_code == 401

        drill = client.get("/analytics/drilldown?department=CSE&topic=machine%20learning", headers=hdr_a)
        assert drill.status_code == 200
        drill_json = drill.json()
        assert len(drill_json["members"]) >= 1
        assert drill_json["topic_detail"] is not None and drill_json["topic_detail"]["topic"] == "machine learning"

        # Section 4-13: Date/dept/topic filters, Dept Analytics, Trends, Network, Papers, Profile, Alerts, Audit, Pipeline Health & Eval Reports
        dash_filtered = client.get("/analytics/dashboard?date_range=30d&department=CSE&topic=retrieval", headers=hdr_a)
        assert dash_filtered.status_code == 200
        assert dash_filtered.json()["filters"]["department"] == "CSE"
        ov = dash_data["overview"]
        for key in (
            "registered_accounts", "total_members", "active_members", "total_students",
            "total_faculty_and_researchers", "total_papers", "uploaded_pdfs",
            "total_library_saves", "total_posts", "total_comments", "total_groups",
            "total_events", "cross_department_collaborations",
        ):
            assert key in ov and isinstance(ov[key], int)

        depts_res = client.get("/analytics/departments?department=CSE&date_range=90d", headers=hdr_a)
        assert depts_res.status_code == 200 and len(depts_res.json()["departments"]) == 1

        trends_res = client.get("/analytics/trends?window_days=7&department=CSE", headers=hdr_a)
        assert trends_res.status_code == 200
        t_json = trends_res.json()
        assert "top_10_topics" in t_json and "emerging_topics" in t_json and "consistently_popular_topics" in t_json

        net_res = client.get("/analytics/network?collaboration_type=collaborations_only", headers=hdr_a)
        assert net_res.status_code == 200
        assert all(e["category"] == "collaboration" for e in net_res.json()["edges"])

        papers_res = client.get("/analytics/papers?sort_by=citations&limit=10", headers=hdr_a)
        assert papers_res.status_code == 200 and papers_res.json()["total"] >= 1
        first_pid = papers_res.json()["items"][0]["paper_id"]
        assert client.get(f"/analytics/papers/{first_pid}", headers=hdr_a).status_code == 200

        prof_res = client.get(f"/admin/users/{student_uid}/profile", headers=hdr_a)
        assert prof_res.status_code == 200 and "password_hash" not in str(prof_res.json())

        if alerts_admin.json():
            aid = alerts_admin.json()[0]["id"]
            rev = client.post(
                f"/admin/monitoring/alerts/{aid}/review",
                headers=hdr_a,
                json={"status": "investigated", "moderation_notes": "Pytest verification note"},
            )
            assert rev.status_code == 200 and rev.json()["status"] == "investigated"
            assert rev.json()["moderation_notes"] == "Pytest verification note"

        health_res = client.get("/admin/pipeline-health", headers=hdr_a)
        assert health_res.status_code == 200 and len(health_res.json()["subsystems"]) >= 5

        audit_res = client.get("/admin/audit-logs?limit=25", headers=hdr_a)
        assert audit_res.status_code == 200 and audit_res.json()["total"] >= 2

        eval_rep = client.get("/evaluation/reports", headers=hdr_a)
        assert eval_rep.status_code == 200 and "latest" in eval_rep.json()
    finally:
        # Clean up synthetic test records so campus DB remains clean
        with psycopg.connect(db_url) as conn:
            with conn.cursor() as cur:
                if created_post_id:
                    cur.execute("DELETE FROM university_posts WHERE id = %s", (created_post_id,))
                if created_saved_id:
                    cur.execute("DELETE FROM user_saved_items WHERE id = %s", (created_saved_id,))
                if created_col_id:
                    cur.execute("DELETE FROM library_collections WHERE id = %s", (created_col_id,))
                for uid in (student_uid, admin_uid):
                    if uid:
                        cur.execute("DELETE FROM admin_audit_logs WHERE admin_user_id = %s OR target_id = %s", (uid, uid))
                        cur.execute(
                            "DELETE FROM activity_events WHERE member_id IN (SELECT id FROM university_members WHERE user_id = %s)",
                            (uid,),
                        )
                        cur.execute("DELETE FROM university_members WHERE user_id = %s", (uid,))
                        cur.execute("DELETE FROM user_profiles WHERE user_id = %s", (uid,))
            conn.commit()
