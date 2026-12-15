"""End-to-end tests covering Profiles, Live External Search, Friends Zone, DMs, Groups, Shares, Notifications, WebSockets & ACLs."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any
import uuid

from fastapi.testclient import TestClient
import httpx
import psycopg
import pymupdf
import pytest

from research_pipeline.api.main import create_app
from research_pipeline.config import Settings
from research_pipeline.mining.external_search import ExternalSearchService

_ARXIV_ATOM_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/2005.11401v4</id>
    <published>2020-05-22T17:00:00Z</published>
    <title>Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks</title>
    <summary>Combining parametric seq2seq generation with dense vector non-parametric Wikipedia memory.</summary>
    <author><name>Patrick Lewis</name></author>
    <author><name>Ethan Perez</name></author>
    <link title="pdf" href="https://arxiv.org/pdf/2005.11401.pdf" rel="related" type="application/pdf" />
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2402.09999v1</id>
    <published>2024-02-15T12:00:00Z</published>
    <title>Modular Diffusion Policies for Dexterous Mobile Robotics</title>
    <summary>Conditioned visuomotor diffusion trajectories on legged mobile manipulators.</summary>
    <author><name>Ananya Sharma</name></author>
    <link title="pdf" href="https://arxiv.org/pdf/2402.09999.pdf" rel="related" type="application/pdf" />
  </entry>
</feed>
"""


def _mock_transport(*, fail_s2: bool = False) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.openalex.org/works" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W302800001",
                            "display_name": "Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks",
                            "publication_year": 2020,
                            "publication_date": "2020-05-22",
                            "doi": "https://doi.org/10.48550/arXiv.2005.11401",
                            "ids": {"doi": "https://doi.org/10.48550/arXiv.2005.11401", "arxiv": "https://arxiv.org/abs/2005.11401"},
                            "cited_by_count": 4820,
                            "authorships": [{"author": {"display_name": "Patrick Lewis"}}, {"author": {"display_name": "Ethan Perez"}}],
                            "abstract_inverted_index": {"Retrieval": [0], "augmented": [1], "generation": [2], "memory": [3]},
                            "best_oa_location": {"pdf_url": "https://arxiv.org/pdf/2005.11401.pdf"},
                            "primary_location": {"landing_page_url": "https://arxiv.org/abs/2005.11401", "source": {"display_name": "NeurIPS"}},
                        },
                        {
                            "id": "https://openalex.org/W400000002",
                            "display_name": "Federated Medical Imaging Without Raw Patient Data Sharing",
                            "publication_year": 2025,
                            "publication_date": "2025-03-10",
                            "doi": "https://doi.org/10.1000/fedmed.2025",
                            "cited_by_count": 140,
                            "authorships": [{"author": {"display_name": "Kavya Menon"}}],
                            "abstract_inverted_index": {"Differential": [0], "privacy": [1], "in": [2], "healthcare": [3]},
                            "best_oa_location": {"pdf_url": "https://example.org/fedmed.pdf"},
                            "primary_location": {"landing_page_url": "https://doi.org/10.1000/fedmed.2025", "source": {"display_name": "IEEE TMI"}},
                        },
                    ]
                },
            )
        if "export.arxiv.org/api/query" in url:
            return httpx.Response(200, text=_ARXIV_ATOM_SAMPLE, headers={"content-type": "application/atom+xml"})
        if "api.semanticscholar.org/graph/v1/paper/search" in url:
            if fail_s2:
                return httpx.Response(429, json={"message": "Rate limit exceeded"})
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "paperId": "s2rag123",
                            "title": "retrieval augmented generation for knowledge intensive nlp tasks",
                            "abstract": "Non-parametric memory meets seq2seq generation.",
                            "year": 2020,
                            "publicationDate": "2020-05-22",
                            "authors": [{"name": "Patrick Lewis"}],
                            "venue": "NeurIPS",
                            "externalIds": {"DOI": "10.48550/arXiv.2005.11401", "ArXiv": "2005.11401"},
                            "openAccessPdf": {"url": "https://arxiv.org/pdf/2005.11401.pdf"},
                            "url": "https://www.semanticscholar.org/paper/s2rag123",
                            "citationCount": 4910,
                        }
                    ]
                },
            )
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_external_search_dedup_partial_failure_and_filters() -> None:
    cfg = Settings(openalex_api_key="secret-test-key", semantic_scholar_api_key="s2-secret-key")
    svc = ExternalSearchService(
        store=object(),
        settings=cfg,
        client_factory=lambda t: httpx.AsyncClient(timeout=t, transport=_mock_transport(fail_s2=False)),
    )
    res = asyncio.run(svc.search(query="Retrieval-Augmented Generation", source="all", limit=15, offset=0))
    assert res["total"] == 3  # 5 raw records merged down to 3 unique works
    assert res["merged_duplicates_hidden"] == 2
    assert res["provider_status"]["openalex"]["status"] == "ok"
    assert res["provider_status"]["arxiv"]["status"] == "ok"
    assert res["provider_status"]["semantic_scholar"]["status"] == "ok"

    rag = next(x for x in res["items"] if "Retrieval" in x["title"])
    assert set(rag["merged_sources"]) == {"openalex", "arxiv", "semantic_scholar"}
    assert rag["open_access_pdf_url"] == "https://arxiv.org/pdf/2005.11401.pdf"
    assert rag["citation_count"] == 4910

    # Partial provider failure tolerance: Semantic Scholar returns 429, OpenAlex & arXiv still succeed cleanly
    svc_degraded = ExternalSearchService(
        store=object(),
        settings=cfg,
        client_factory=lambda t: httpx.AsyncClient(timeout=t, transport=_mock_transport(fail_s2=True)),
    )
    res_deg = asyncio.run(svc_degraded.search(query="Retrieval-Augmented Generation", source="all", limit=15))
    assert res_deg["provider_status"]["semantic_scholar"]["status"] == "rate_limited"
    assert res_deg["provider_status"]["openalex"]["status"] == "ok"
    assert len(res_deg["warnings"]) == 1
    assert res_deg["total"] >= 2

    # Author & year filter check
    res_auth = asyncio.run(
        svc.search(query="diffusion", author="Ananya Sharma", year_from=2023, year_to=2026)
    )
    assert res_auth["total"] == 1
    assert str(res_auth["items"][0]["arxiv_id"]).startswith("2402.09999")


def _make_valid_pdf_bytes(text: str = "Chanakya Confidential Manuscript") -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    raw = doc.tobytes()
    doc.close()
    return raw


def _make_valid_png_bytes() -> bytes:
    # Minimal 1x1 valid PNG signature + IHDR + IDAT + IEND
    return (
        b"\x89PNG\r\n\x1a\n"
        b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
        b"\x00\x00\x00\x0cIDATx\x9cc`\x00\x00\x00\x02\x00\x01\xe2!\xbc3"
        b"\x00\x00\x00\x00IEND\xaeB`\x82"
    )


def test_social_external_messaging_groups_shares_notifications_and_ws_e2e(tmp_path) -> None:
    """Full PostgreSQL + API + WebSocket E2E verification across scenarios 1-17."""
    db_url = os.getenv("DATABASE_URL") or Settings().database_url
    try:
        with psycopg.connect(db_url, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"Live PostgreSQL unreachable for integration suite: {exc}")

    cfg = Settings(
        data_dir=tmp_path / "data",
        papers_dir=tmp_path / "data" / "papers",
        library_inbox_dir=tmp_path / "data" / "library",
        uploads_dir=tmp_path / "data" / "uploads",
        openalex_api_key="test-oa-key",
        semantic_scholar_api_key="test-s2-key",
    )
    app = create_app(cfg)
    app.state.ingest_pipeline.init_storage()
    app.state.external_search_service = ExternalSearchService(
        app.state.ingest_pipeline.store,
        cfg,
        client_factory=lambda t: httpx.AsyncClient(timeout=t, transport=_mock_transport(fail_s2=False)),
    )

    client = TestClient(app)
    suffix = uuid.uuid4().hex[:8]
    created_uids: list[str] = []
    created_paper_ids: list[int] = []
    created_group_ids: list[int] = []

    def reg(name: str, dept: str = "CSE", role: str = "student") -> dict[str, Any]:
        email = f"{name.lower().replace(' ', '.')}.{suffix}@xyzuniversity.edu.in"
        r = client.post(
            "/auth/register",
            json={"email": email, "password": "password123", "full_name": name, "department": dept, "role": role},
        )
        assert r.status_code == 200, r.text
        data = r.json()
        created_uids.append(str(data["profile"]["user_id"]))
        return data

    try:
        alice = reg("Alice Researcher", "CSE", "student")
        bob = reg("Bob Collaborator", "CSE", "student")
        charlie = reg("Charlie Peer", "ROB", "student")

        hdr_a = {"Authorization": f"Bearer {alice['access_token']}"}
        hdr_b = {"Authorization": f"Bearer {bob['access_token']}"}
        hdr_c = {"Authorization": f"Bearer {charlie['access_token']}"}
        uid_a = str(alice["profile"]["user_id"])
        uid_b = str(bob["profile"]["user_id"])
        uid_c = str(charlie["profile"]["user_id"])
        mid_a = int(alice["profile"]["member_id"])

        # ── Scenario 1: Profile avatar, publications, privacy & non-escalation ─
        # Reject bogus disguised binary avatar
        bad_av = client.post("/users/me/avatar", headers=hdr_a, files={"file": ("evil.png", b"MZ\x90\x00notpng", "image/png")})
        assert bad_av.status_code == 400

        ok_av = client.post("/users/me/avatar", headers=hdr_a, files={"file": ("me.png", _make_valid_png_bytes(), "image/png")})
        assert ok_av.status_code == 200
        avatar_url = ok_av.json()["avatar_url"]
        assert avatar_url.startswith("/api/uploads/avatars/")
        assert client.get(avatar_url.removeprefix("/api")).status_code == 200

        # Non-admin role escalation blocked cleanly on both endpoints
        esc1 = client.put("/auth/me", headers=hdr_a, json={"full_name": "Alice", "role": "admin", "department": "CSE"})
        assert esc1.status_code == 403
        esc2 = client.put("/users/me/profile", headers=hdr_a, json={"full_name": "Alice", "role": "admin"})
        assert esc2.status_code == 403

        # Update skills, topics, privacy (hide email & friends)
        upd = client.put(
            "/users/me/profile",
            headers=hdr_a,
            json={
                "full_name": "Alice Updated",
                "bio": "Researching hybrid RAG & vector indexes",
                "homepage_url": "https://xyzuniversity.edu.in/~alice",
                "publications_url": "https://scholar.google.com/citations?user=alice",
                "interests": ["rag-and-llms", "vector-databases"],
                "skills": ["Python", "PostgreSQL", "pgvector"],
                "topics": ["Retrieval-Augmented Generation"],
                "privacy_settings": {"show_email": False, "show_friends": False},
            },
        )
        assert upd.status_code == 200
        assert "Python" in upd.json()["skills"]

        # Add publication & forbid Bob deleting Alice's publication
        pub = client.post(
            "/users/me/publications",
            headers=hdr_a,
            json={"title": "RAG Bench 2026", "authors": ["Alice Updated"], "venue": "ICML", "published_year": 2026, "doi": "10.1000/rag26"},
        )
        assert pub.status_code == 200
        pub_id = int(pub.json()["id"])
        assert client.delete(f"/users/me/publications/{pub_id}", headers=hdr_b).status_code == 403

        # Bob inspects Alice's profile: email must be masked by show_email=False
        view_a_by_b = client.get(f"/users/{uid_a}/profile", headers=hdr_b).json()
        assert view_a_by_b["email"] is None
        assert len(view_a_by_b["publications"]) == 1

        # ── Scenarios 2-4: Live external search, cache hit & explicit save ─────
        ext1 = client.get("/search/external?q=Retrieval-Augmented+Generation&refresh=true", headers=hdr_a)
        assert ext1.status_code == 200
        d_ext1 = ext1.json()
        assert d_ext1["cached"] is False
        assert d_ext1["merged_duplicates_hidden"] == 2
        assert "secret-test-key" not in json.dumps(d_ext1)
        assert "s2-secret-key" not in json.dumps(d_ext1)

        # Second identical search hits PostgreSQL external_search_cache
        ext2 = client.get("/search/external?q=Retrieval-Augmented+Generation", headers=hdr_a)
        assert ext2.status_code == 200
        assert ext2.json()["cached"] is True

        # Explicitly save external paper to Chanakya Library without auto-download
        top_ext = d_ext1["items"][0]
        saved_ext = client.post(
            "/library/save-external",
            headers=hdr_a,
            json={
                "title": top_ext["title"],
                "authors": top_ext["authors"],
                "abstract": top_ext["abstract"],
                "source": "openalex",
                "source_url": top_ext["url"],
                "open_access_pdf_url": top_ext["open_access_pdf_url"],
                "doi": top_ext["doi"],
                "arxiv_id": top_ext["arxiv_id"],
                "openalex_id": top_ext["openalex_id"],
                "published_year": top_ext["published_year"],
                "download_pdf": False,
            },
        )
        assert saved_ext.status_code == 200
        assert saved_ext.json()["pdf_downloaded"] is False
        assert any(it["title"] == top_ext["title"] for it in client.get("/library/saved", headers=hdr_a).json())

        # ── Scenarios 5-8 & 17: Follows vs Friends, Mutuals, Graph & Unfriend ─
        assert client.post(f"/researchers/{mid_a}/follow", headers=hdr_b).status_code == 200

        fr_ab = client.post(f"/friends/requests/{uid_b}", headers=hdr_a, json={"message": "Let us collaborate!"})
        assert fr_ab.status_code == 200
        fr_ab_id = int(fr_ab.json()["id"])

        # Sender cannot accept their own sent request
        assert client.post(f"/friends/requests/{fr_ab_id}/accept", headers=hdr_a).status_code == 403
        # Bob sees unread notification & accepts
        bob_notifs = client.get("/notifications", headers=hdr_b).json()
        assert bob_notifs["unread_count"] >= 1
        assert client.post(f"/friends/requests/{fr_ab_id}/accept", headers=hdr_b).status_code == 200

        # Alice & Bob both friend Charlie => mutual friends count == 1
        r_ac = client.post(f"/friends/requests/{uid_c}", headers=hdr_a).json()
        client.post(f"/friends/requests/{r_ac['id']}/accept", headers=hdr_c)
        r_bc = client.post(f"/friends/requests/{uid_c}", headers=hdr_b).json()
        client.post(f"/friends/requests/{r_bc['id']}/accept", headers=hdr_c)

        # show_friends=False respected when Bob requests mutuals with Alice; turn it back True and verify
        assert client.get(f"/friends/mutual/{uid_a}", headers=hdr_b).json()["hidden_by_privacy"] is True
        client.put("/users/me/profile", headers=hdr_a, json={"full_name": "Alice Updated", "privacy_settings": {"show_friends": True}})
        mut = client.get(f"/friends/mutual/{uid_a}", headers=hdr_b).json()
        assert mut["count"] == 1
        assert mut["items"][0]["user_id"] == uid_c

        # Interactive social graph endpoint
        net = client.get(f"/users/{uid_a}/network", headers=hdr_a).json()
        assert net["stats"]["friends_count"] >= 2
        assert any(e["edge_type"] in {"friend", "mutual_friend"} for e in net["edges"])

        # Unfriend removes friendship ONLY while Bob still follows Alice
        assert client.delete(f"/friends/{uid_c}", headers=hdr_a).status_code == 200
        assert client.delete(f"/friends/{uid_b}", headers=hdr_a).status_code == 200
        prof_a_after = client.get(f"/users/{uid_a}/profile", headers=hdr_b).json()
        assert prof_a_after["is_friend"] is False
        assert prof_a_after["is_following"] is True  # Follow stayed strictly separate!

        # ── Scenarios 9, 10, 17: Private 1-to-1 Messaging, WS, Dedup, ACL, Block ─
        conv = client.post("/messages/conversations", headers=hdr_a, json={"target_user_id": uid_b}).json()
        cid = int(conv["id"])

        # WebSocket realtime auth rejection & authorized delivery
        with pytest.raises(Exception):
            with client.websocket_connect("/ws/realtime?token=invalid-token"):
                pass

        with client.websocket_connect(f"/ws/realtime?token={bob['access_token']}") as ws_bob:
            hello = ws_bob.receive_json()
            assert hello["type"] == "connected"

            cmsg_id = f"retry-key-{suffix}"
            m1 = client.post(
                f"/messages/conversations/{cid}/messages",
                headers=hdr_a,
                json={"body": "Hello Bob via WS test", "client_msg_id": cmsg_id},
            )
            assert m1.status_code == 200
            # Duplicate retry with same client_msg_id must NOT create a second message
            m1_dup = client.post(
                f"/messages/conversations/{cid}/messages",
                headers=hdr_a,
                json={"body": "Hello Bob via WS test", "client_msg_id": cmsg_id},
            )
            assert m1_dup.status_code == 200
            assert m1_dup.json()["id"] == m1.json()["id"]

            ws_ev = ws_bob.receive_json()
            assert ws_ev["type"] in {"dm_message", "notification"}

        # Upload safe attachment & verify non-participant Charlie is denied (403)
        att_res = client.post(
            f"/messages/conversations/{cid}/attachments",
            headers=hdr_a,
            files={"file": ("notes.txt", b"Shared experiment notes", "text/plain")},
            data={"body": "Check notes"},
        )
        assert att_res.status_code == 200
        att_url = att_res.json()["attachments"][0]["url"].removeprefix("/api")
        assert client.get(att_url, headers=hdr_b).status_code == 200
        assert client.get(att_url, headers=hdr_c).status_code == 403
        assert client.get(f"/messages/conversations/{cid}", headers=hdr_c).status_code == 403

        # Read receipt & per-user delete conversation without wiping peer's thread
        assert client.post(f"/messages/conversations/{cid}/read", headers=hdr_b).status_code == 200
        assert client.delete(f"/messages/conversations/{cid}", headers=hdr_a).status_code == 200
        assert all(c["id"] != cid for c in client.get("/messages/conversations", headers=hdr_a).json())
        assert any(c["id"] == cid for c in client.get("/messages/conversations", headers=hdr_b).json())

        # Blocking blocks DM and friend request symmetrically
        assert client.post(f"/users/{uid_a}/block", headers=hdr_b).status_code == 200
        assert client.post(f"/messages/conversations/{cid}/messages", headers=hdr_a, json={"body": "Should fail"}).status_code == 403
        assert client.post(f"/friends/requests/{uid_b}", headers=hdr_a).status_code == 403
        assert client.delete(f"/users/{uid_a}/block", headers=hdr_b).status_code == 200

        # ── Scenarios 11, 12, 14: Groups, Private ACLs, Join Approval, Ownership ─
        grp = client.post(
            "/groups",
            headers=hdr_a,
            json={"name": f"RAG Lab {suffix}", "description": "Private lab", "visibility": "private", "topics": ["rag"]},
        ).json()
        gid = int(grp["id"])
        created_group_ids.append(gid)

        # Non-member Charlie cannot inspect private group or messages
        assert client.get(f"/groups/{gid}", headers=hdr_c).status_code == 403
        assert client.get(f"/groups/{gid}/messages", headers=hdr_c).status_code == 403

        # Charlie requests to join -> Alice approves
        jr = client.post(f"/groups/{gid}/join", headers=hdr_c).json()
        assert jr["status"] == "requested"
        g_det = client.get(f"/groups/{gid}", headers=hdr_a).json()
        req_id = int(g_det["join_requests"][0]["id"])
        assert client.post(f"/groups/{gid}/requests/{req_id}/approve", headers=hdr_a).status_code == 200

        # Alice invites Bob -> Bob accepts invitation
        inv = client.post(f"/groups/{gid}/invite", headers=hdr_a, json={"user_id": uid_b}).json()
        assert client.post(f"/groups/{gid}/invitations/{inv['id']}/accept", headers=hdr_b).status_code == 200

        # Post @mention message to Bob inside group
        gmsg = client.post(
            f"/groups/{gid}/messages",
            headers=hdr_c,
            json={"body": f"Hey @{bob['profile']['full_name'].replace(' ', '')}, review this baseline!"},
        )
        assert gmsg.status_code == 200
        assert len(client.get(f"/groups/{gid}/messages", headers=hdr_b).json()) >= 1

        # Owner Alice cannot leave without transferring ownership first
        assert client.post(f"/groups/{gid}/leave", headers=hdr_a).status_code == 409
        assert client.post(f"/groups/{gid}/transfer", headers=hdr_a, json={"new_owner_user_id": uid_c}).status_code == 200
        assert client.post(f"/groups/{gid}/leave", headers=hdr_a).status_code == 200

        # ── Scenarios 13, 15, 16: Sharing ACLs (Private PDF block) & Notifications ─
        priv_up = client.post(
            "/documents/upload",
            headers=hdr_a,
            files={"file": (f"secret_{suffix}.pdf", _make_valid_pdf_bytes("Private Thesis Draft"), "application/pdf")},
            data={"title": f"Secret Draft {suffix}", "visibility": "private", "force": "true"},
        )
        assert priv_up.status_code == 200
        priv_pid = int(priv_up.json()["paper_id"])
        created_paper_ids.append(priv_pid)

        # Sharing private PDF via internal share MUST be forbidden (403)
        priv_share = client.post(
            "/shares",
            headers=hdr_a,
            json={
                "content_type": "paper",
                "content_id": str(priv_pid),
                "target_type": "friend",
                "recipient_user_ids": [uid_b],
                "payload": {"paper_id": priv_pid, "title": "Secret Draft"},
            },
        )
        assert priv_share.status_code == 403

        # Sharing public post / external paper to group & checking received/sent + read-all notifications
        ext_share = client.post(
            "/shares",
            headers=hdr_b,
            json={
                "content_type": "external_paper",
                "content_id": "2005.11401",
                "target_type": "conversation",
                "conversation_id": cid,
                "note": "Must read this RAG paper",
                "payload": {"title": "Retrieval-Augmented Generation", "arxiv_id": "2005.11401"},
            },
        )
        assert ext_share.status_code == 200
        assert len(client.get("/shares/received", headers=hdr_a).json()) >= 1
        assert len(client.get("/shares/sent", headers=hdr_b).json()) >= 1

        # Notifications mark read & read-all persist cleanly
        n_before = client.get("/notifications", headers=hdr_a).json()
        assert n_before["unread_count"] >= 1
        first_nid = n_before["items"][0]["id"]
        client.post(f"/notifications/{first_nid}/read", headers=hdr_a)
        client.post("/notifications/read-all", headers=hdr_a)
        assert client.get("/notifications", headers=hdr_a).json()["unread_count"] == 0
    finally:
        with psycopg.connect(db_url) as conn:
            with conn.cursor() as cur:
                for gid in created_group_ids:
                    cur.execute("DELETE FROM groups WHERE id = %s", (gid,))
                for pid in created_paper_ids:
                    cur.execute("DELETE FROM papers WHERE id = %s", (pid,))
                for uid in created_uids:
                    cur.execute("DELETE FROM university_members WHERE user_id = %s", (uid,))
                    cur.execute("DELETE FROM user_profiles WHERE user_id = %s", (uid,))
            conn.commit()
