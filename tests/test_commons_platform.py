"""Tests covering onboarding, personalized independent feeds, posts, follows & private doc ACLs."""

from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any

from fastapi.testclient import TestClient
import pymupdf

from research_pipeline.api.main import create_app
from research_pipeline.config import Settings
from research_pipeline.db.seed_interests import INITIAL_INTERESTS


class _StubCommonsAndAuthStore:
    """In-memory multi-user store exercising full isolation, interests, feeds, and document ACLs."""

    def __init__(self) -> None:
        self.users: dict[str, dict[str, Any]] = {}
        self.users_by_email: dict[str, str] = {}
        self.sessions: dict[str, str] = {}
        self.members: dict[int, dict[str, Any]] = {}
        self.member_by_uid: dict[str, int] = {}
        self.follows: set[tuple[int, int]] = set()
        self.interests: list[dict[str, Any]] = [
            {
                "id": idx,
                "slug": item.slug,
                "name": item.name,
                "description": item.description,
                "keywords": list(item.keywords),
                "sort_order": item.sort_order,
            }
            for idx, item in enumerate(INITIAL_INTERESTS, start=1)
        ]
        self.user_interests: dict[str, set[int]] = {}
        self.posts: dict[int, dict[str, Any]] = {
            101: {
                "id": 101,
                "author_id": 1,
                "author_name": "Dr. Kavya Menon",
                "author_role": "faculty",
                "author_department": "CSE",
                "author_user_id": None,
                "department": "CSE",
                "title": "Hybrid RAG and Vector Database Indexing Benchmarks",
                "body": "Comparing pgvector cosine retrieval with keyword FTS for LLMs.",
                "tags": ["rag", "llm", "vector"],
                "post_interests": [{"id": 3, "slug": "rag-and-llms", "name": "RAG and LLMs", "relevance": 1.0}],
                "paper_id": None,
                "upvotes": 10,
                "share_count": 0,
                "is_deleted": False,
                "created_at": datetime(2026, 11, 25, tzinfo=timezone.utc),
                "updated_at": datetime(2026, 11, 25, tzinfo=timezone.utc),
            },
            102: {
                "id": 102,
                "author_id": 2,
                "author_name": "Prof. Rohan Hegde",
                "author_role": "faculty",
                "author_department": "ROB",
                "author_user_id": None,
                "department": "ROB",
                "title": "Autonomous Visual-LiDAR SLAM for Mobile Robotics",
                "body": "Sensor fusion and autonomous control policies in ROS2.",
                "tags": ["robotics", "slam"],
                "post_interests": [{"id": 11, "slug": "robotics", "name": "Robotics", "relevance": 1.0}],
                "paper_id": None,
                "upvotes": 10,
                "share_count": 0,
                "is_deleted": False,
                "created_at": datetime(2026, 11, 25, tzinfo=timezone.utc),
                "updated_at": datetime(2026, 11, 25, tzinfo=timezone.utc),
            },
        }
        self.votes: set[tuple[int, str]] = set()
        self.saves: set[tuple[int, str]] = set()
        self.hidden: set[tuple[int, str]] = set()
        self.comments: dict[int, list[dict[str, Any]]] = {}
        self.papers: dict[int, dict[str, Any]] = {}
        self.paper_passages: dict[int, list[dict[str, Any]]] = {}
        self.paper_pages: dict[int, list[dict[str, Any]]] = {}
        self.doc_access: dict[int, dict[str, str]] = {}
        self.chats: dict[int, dict[str, Any]] = {}
        self._next_member = 10
        self._next_post = 200
        self._next_paper = 10
        self._next_chat = 1

    def ensure_schema(self) -> None:
        return None

    def get_stats(self) -> dict[str, Any]:
        return {"paper_count": len(self.papers), "passage_count": 0, "by_source": {}}

    def get_commons_stats(self) -> dict[str, Any]:
        return {"papers": len(self.papers), "passages": 0}

    def get_user_auth_by_email(self, email: str) -> dict[str, Any] | None:
        uid = self.users_by_email.get(email.strip().lower())
        return dict(self.users[uid]) if uid else None

    def create_local_user(self, **kwargs) -> dict[str, Any]:
        email = kwargs["email"].strip().lower()
        if email in self.users_by_email:
            raise ValueError(f"An account for {email} already exists.")
        uid = kwargs["user_id"]
        mid = self._next_member
        self._next_member += 1
        row = {
            **kwargs,
            "email": email,
            "onboarding_completed": False,
            "member_id": mid,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        }
        self.users[uid] = row
        self.users_by_email[email] = uid
        self.member_by_uid[uid] = mid
        self.members[mid] = {
            "id": mid,
            "user_id": uid,
            "name": row["full_name"],
            "email": email,
            "role": row["role"],
            "department": row.get("department") or "CSE",
            "interests": [],
        }
        return {k: v for k, v in row.items() if k != "password_hash"}

    def create_session(self, user_id: str, token_hash: str, *, ttl_days: int = 30) -> None:
        self.sessions[token_hash] = user_id

    def get_user_by_session_token_hash(self, token_hash: str) -> dict[str, Any] | None:
        uid = self.sessions.get(token_hash)
        if not uid or uid not in self.users:
            return None
        return {k: v for k, v in self.users[uid].items() if k != "password_hash"}

    def list_interests(self) -> list[dict[str, Any]]:
        return self.interests

    def get_user_interests(self, user_id: str) -> dict[str, Any]:
        ids = self.user_interests.get(user_id, set())
        return {
            "onboarding_completed": bool(self.users[user_id]["onboarding_completed"]),
            "interests": [it for it in self.interests if it["id"] in ids],
            "scores": [],
        }

    def set_user_interests(self, user_id: str, *, interest_ids=None, interest_slugs=None, mark_onboarding_complete=True):
        ids = {int(i) for i in (interest_ids or [])}
        chosen = [it for it in self.interests if it["id"] in ids]
        if not chosen:
            raise ValueError("Please select at least one valid research interest.")
        self.user_interests[user_id] = {it["id"] for it in chosen}
        self.users[user_id]["onboarding_completed"] = mark_onboarding_complete
        self.users[user_id]["interests"] = [it["name"] for it in chosen]
        return self.get_user_interests(user_id)

    def get_feed(self, *, user_id=None, section="for_you", limit=20, offset=0, query=None, paper_id=None):
        user_ints = self.user_interests.get(user_id or "", set())
        items = []
        for p in self.posts.values():
            if p["is_deleted"]:
                continue
            if section != "not_interested" and (p["id"], user_id) in self.hidden:
                continue
            if section == "saved" and (p["id"], user_id) not in self.saves:
                continue
            item = dict(p)
            p_ids = {pi["id"] for pi in p["post_interests"]}
            match_score = 2.0 if (user_ints & p_ids) else 0.1
            item["recommendation_score"] = match_score + math.log1p(p["upvotes"]) * 0.05
            item["user_upvoted"] = (p["id"], user_id) in self.votes
            item["user_saved"] = (p["id"], user_id) in self.saves
            item["comment_count"] = len(self.comments.get(p["id"], []))
            items.append(item)
        items.sort(key=lambda x: x["recommendation_score"], reverse=True)
        return {"section": section, "total": len(items), "items": items[offset : offset + limit]}

    def toggle_upvote(self, post_id: int, *, user_id: str, upvote: bool):
        key = (post_id, user_id)
        if upvote and key not in self.votes:
            self.votes.add(key)
            self.posts[post_id]["upvotes"] += 1
        elif not upvote and key in self.votes:
            self.votes.remove(key)
            self.posts[post_id]["upvotes"] -= 1
        return {"post_id": post_id, "upvoted": upvote, "upvotes": self.posts[post_id]["upvotes"]}

    def toggle_save(self, post_id: int, *, user_id: str, save: bool):
        key = (post_id, user_id)
        if save:
            self.saves.add(key)
        else:
            self.saves.discard(key)
        return {"post_id": post_id, "saved": save}

    def get_paper_summary_by_sha256(self, sha256: str):
        for p in self.papers.values():
            if p["sha256"] == sha256:
                return p
        return None

    def upsert_paper_with_passages(self, paper, extracted, passages, embeddings, **kwargs):
        pid = self._next_paper
        self._next_paper += 1
        owner = kwargs.get("owner_user_id")
        vis = kwargs.get("visibility", "public")
        self.papers[pid] = {
            "id": pid,
            "sha256": paper.sha256,
            "source": paper.source,
            "title": paper.title or extracted.title,
            "authors": paper.authors,
            "page_count": extracted.page_count,
            "passage_count": len(passages),
            "section_count": len(extracted.sections),
            "pdf_path": str(paper.pdf_path),
            "owner_user_id": owner,
            "visibility": vis,
            "processing_status": "processed",
            "processing_error": None,
            "ocr_pages": [],
        }
        self.paper_passages[pid] = [
            {
                "passage_id": idx + 1,
                "paper_id": pid,
                "chunk_index": c.chunk_index,
                "section_title": c.section_title,
                "page_start": c.page_start,
                "page_end": c.page_end,
                "passage": c.text,
                "title": self.papers[pid]["title"],
                "authors": paper.authors,
                "year": 2026,
                "doi": None,
                "arxiv_id": None,
                "openalex_id": None,
                "source": paper.source,
                "source_id": None,
                "url": None,
                "pdf_path": str(paper.pdf_path),
                "similarity": 0.92,
            }
            for idx, c in enumerate(passages)
        ]
        self.paper_pages[pid] = [
            {"page_number": p.page_number, "text": p.text, "char_count": len(p.text), "is_scanned": False, "ocr_applied": False}
            for p in extracted.pages
        ]
        if owner:
            self.doc_access.setdefault(pid, {})[owner] = "owner"
        return pid

    def user_can_access_document(self, paper_id: int, user_id: str | None) -> bool:
        p = self.papers.get(paper_id)
        if not p:
            return False
        if p["visibility"] == "public":
            return True
        if not user_id:
            return False
        return p.get("owner_user_id") == user_id or user_id in self.doc_access.get(paper_id, {})

    def list_papers(self, limit: int = 25, *, authorized_user_id: str | None = None):
        return [p for pid, p in self.papers.items() if self.user_can_access_document(pid, authorized_user_id)]

    def search_passages(self, query_embedding, *, query_text=None, top_k=5, source_filter=None, paper_id=None, authorized_user_id=None):
        out = []
        for pid, rows in self.paper_passages.items():
            if not self.user_can_access_document(pid, authorized_user_id):
                continue
            if paper_id is not None and pid != paper_id:
                continue
            out.extend(rows)
        return out[:top_k]

    def get_paper_passages(self, paper_id: int):
        return self.paper_passages.get(paper_id, [])

    def share_document(self, paper_id: int, *, owner_user_id: str, target_email: str, access_level: str = "read"):
        p = self.papers.get(paper_id)
        if not p:
            raise LookupError("Missing")
        if p["owner_user_id"] != owner_user_id:
            raise PermissionError("Only owner can share")
        target_uid = self.users_by_email[target_email.strip().lower()]
        self.doc_access.setdefault(paper_id, {})[target_uid] = access_level
        p["visibility"] = "shared"
        return {"paper_id": paper_id, "shared_with_email": target_email}


class _MonkeyCommonsRepo:
    """Adapter pointing CommonsRepository-style endpoints onto _StubCommonsAndAuthStore."""

    def __init__(self, store: _StubCommonsAndAuthStore) -> None:
        self.store = store

    def __getattr__(self, name):
        return getattr(self.store, name)

    def get_document_detail(self, paper_id: int, *, user_id: str | None):
        if paper_id not in self.store.papers:
            return None
        if not self.store.user_can_access_document(paper_id, user_id):
            raise PermissionError("You do not have permission to view this document.")
        return {**self.store.papers[paper_id], "pages": self.store.paper_pages[paper_id], "shared_with": [], "can_edit": True}

    def list_documents_scoped(self, *, user_id=None, query=None, scope="all", limit=100, offset=0):
        return self.store.list_papers(limit=limit, authorized_user_id=user_id)

    def delete_document_scoped(self, paper_id: int, *, user_id=None):
        p = self.store.papers.get(paper_id)
        if not p:
            return None
        if p.get("owner_user_id") and p["owner_user_id"] != user_id:
            raise PermissionError("Only the owner can delete this uploaded document.")
        return self.store.papers.pop(paper_id)


def _sample_pdf_bytes(title: str, body: str) -> bytes:
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), title, fontsize=16)
    p1.insert_text((72, 110), "1. Methodology", fontsize=13)
    p1.insert_text((72, 130), body, fontsize=10)
    raw = doc.tobytes()
    doc.close()
    return raw


def test_multi_user_onboarding_independent_feeds_and_private_pdf_isolation(tmp_path) -> None:
    cfg = Settings(
        data_dir=tmp_path / "data",
        papers_dir=tmp_path / "data" / "papers",
        library_inbox_dir=tmp_path / "data" / "library",
        auth_required=True,
    )
    app = create_app(cfg)
    stub_store = _StubCommonsAndAuthStore()
    stub_embedder = type(
        "_E",
        (),
        {"embed_query": lambda *_: [0.1] * 384, "embed_passages": lambda _, xs: [[0.1] * 384 for _ in xs]},
    )()
    app.state.ingest_pipeline.store = stub_store
    app.state.ingest_pipeline.embedder = stub_embedder
    app.state.qa_pipeline.store = stub_store
    app.state.qa_pipeline.embedder = stub_embedder
    app.state.commons_repo = _MonkeyCommonsRepo(stub_store)
    client = TestClient(app)

    # 1. Two independent users register
    reg_a = client.post("/auth/register", json={"email": "usera.eai24@xyzuniversity.edu.in", "password": "password123"}).json()
    reg_b = client.post("/auth/register", json={"email": "userb.rob24@xyzuniversity.edu.in", "password": "password123"}).json()
    hdr_a = {"Authorization": f"Bearer {reg_a['access_token']}"}
    hdr_b = {"Authorization": f"Bearer {reg_b['access_token']}"}

    assert reg_a["profile"]["onboarding_completed"] is False

    # Empty onboarding selection rejected
    assert client.post("/users/me/interests", headers=hdr_a, json={"interest_ids": []}).status_code == 422

    # 2. User A selects RAG and LLMs (id=3); User B selects Robotics (id=11)
    int_a = client.post("/users/me/interests", headers=hdr_a, json={"interest_ids": [3]})
    int_b = client.post("/users/me/interests", headers=hdr_b, json={"interest_ids": [11]})
    assert int_a.status_code == 200 and int_a.json()["onboarding_completed"] is True
    assert int_b.status_code == 200 and int_b.json()["onboarding_completed"] is True

    # 3. Different personalized feeds
    feed_a = client.get("/feed?section=for_you", headers=hdr_a).json()["items"]
    feed_b = client.get("/feed?section=for_you", headers=hdr_b).json()["items"]
    assert feed_a[0]["id"] == 101  # RAG post first for User A
    assert feed_b[0]["id"] == 102  # Robotics post first for User B

    # 4. User A's saves and upvotes stay scoped to User A
    client.post("/posts/101/upvote", headers=hdr_a)
    client.post("/posts/101/save", headers=hdr_a)
    saved_a = client.get("/feed/saved", headers=hdr_a).json()["items"]
    saved_b = client.get("/feed/saved", headers=hdr_b).json()["items"]
    assert [p["id"] for p in saved_a] == [101]
    assert saved_b == []

    # 5. User A uploads a private PDF -> User B cannot access/retrieve/delete until shared
    pdf_bytes = _sample_pdf_bytes("Private RAG Notes", "Semantic search uses dense vectors for retrieval.")
    up = client.post(
        "/documents/upload",
        headers=hdr_a,
        files={"file": ("private_rag.pdf", pdf_bytes, "application/pdf")},
        data={"visibility": "private", "title": "Private RAG Notes"},
    )
    assert up.status_code == 200
    doc_id = up.json()["paper_id"]

    assert client.get(f"/documents/{doc_id}", headers=hdr_a).status_code == 200
    assert client.get(f"/documents/{doc_id}", headers=hdr_b).status_code == 403
    assert client.post("/retrieve", headers=hdr_b, json={"question": "semantic search", "paper_id": doc_id}).status_code == 403
    assert client.post("/ask", headers=hdr_b, json={"question": "Summarize this paper", "paper_id": doc_id}).status_code == 403
    assert client.delete(f"/documents/{doc_id}", headers=hdr_b).status_code == 403

    # User B searching across all docs still gets zero chunks from A's private doc
    assert client.post("/retrieve", headers=hdr_b, json={"question": "semantic search"}).json() == []

    # User A explicitly shares with User B -> now User B can view & retrieve!
    share = client.post(
        f"/documents/{doc_id}/share",
        headers=hdr_a,
        json={"email": "userb.rob24@xyzuniversity.edu.in"},
    )
    assert share.status_code == 200
    assert client.get(f"/documents/{doc_id}", headers=hdr_b).status_code == 200

    # 6. Manual feed weight overrides are disabled (scoring weights stay automatic)
    assert client.put("/recommendations/settings", headers=hdr_a, json={"weight_view": 15.0}).status_code in (404, 405)


def test_automatic_alpha_profile_adapts_by_interaction_maturity() -> None:
    from research_pipeline.db.seed_interests import DEFAULT_RECOMMENDATION_WEIGHTS
    from research_pipeline.storage.commons_store import CommonsRepository

    cold_start = CommonsRepository._automatic_alpha_profile(
        DEFAULT_RECOMMENDATION_WEIGHTS,
        interaction_count=0,
        has_explicit=True,
        has_behavioral=False,
        has_following=False,
    )
    mature = CommonsRepository._automatic_alpha_profile(
        DEFAULT_RECOMMENDATION_WEIGHTS,
        interaction_count=30,
        has_explicit=True,
        has_behavioral=True,
        has_following=True,
    )
    assert cold_start["alpha_behavioral"] == 0.0
    assert mature["alpha_behavioral"] > cold_start["alpha_behavioral"]
    assert mature["alpha_following"] > cold_start["alpha_following"]
    assert math.isclose(
        sum(
            mature[k]
            for k in (
                "alpha_explicit",
                "alpha_behavioral",
                "alpha_topic_similarity",
                "alpha_popularity",
                "alpha_freshness",
                "alpha_following",
            )
        ),
        1.0,
        abs_tol=0.01,
    )
