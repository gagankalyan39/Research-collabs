"""Tests for local PostgreSQL auth, @xyzuniversity.edu.in validation, email parsing & profile editing."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from research_pipeline.api.main import create_app
from research_pipeline.auth import (
    hash_password,
    normalize_and_validate_email,
    parse_university_email,
    verify_password,
)
from research_pipeline.config import Settings


class _StubLocalAuthStore:
    def __init__(self) -> None:
        self.chats: dict[int, dict[str, Any]] = {}
        self.users_by_id: dict[str, dict[str, Any]] = {}
        self.users_by_email: dict[str, str] = {}
        self.sessions: dict[str, str] = {}
        self._next_chat_id = 1

    def ensure_schema(self) -> None:
        return None

    def get_user_auth_by_email(self, email: str) -> dict[str, Any] | None:
        uid = self.users_by_email.get(email.strip().lower())
        return dict(self.users_by_id[uid]) if uid else None

    def create_local_user(self, **kwargs) -> dict[str, Any]:
        email = str(kwargs["email"]).strip().lower()
        if email in self.users_by_email:
            raise ValueError(f"An account for {email} already exists.")
        uid = str(kwargs["user_id"])
        row = {**kwargs, "email": email, "created_at": "2026-11-27T00:00:00Z", "updated_at": "2026-11-27T00:00:00Z"}
        self.users_by_id[uid] = row
        self.users_by_email[email] = uid
        return {k: v for k, v in row.items() if k != "password_hash"}

    def upsert_user_profile(self, **kwargs) -> dict[str, Any]:
        uid = str(kwargs["user_id"])
        existing = self.users_by_id.get(uid, {})
        row = {**existing, **{k: v for k, v in kwargs.items() if v is not None or k not in ("password_hash",)}}
        if kwargs.get("password_hash") is not None:
            row["password_hash"] = kwargs["password_hash"]
        self.users_by_id[uid] = row
        self.users_by_email[row["email"]] = uid
        return {k: v for k, v in row.items() if k != "password_hash"}

    def create_session(self, user_id: str, token_hash: str, *, ttl_days: int = 30) -> None:
        self.sessions[token_hash] = user_id

    def get_user_by_session_token_hash(self, token_hash: str) -> dict[str, Any] | None:
        uid = self.sessions.get(token_hash)
        if not uid or uid not in self.users_by_id:
            return None
        return {k: v for k, v in self.users_by_id[uid].items() if k != "password_hash"}

    def delete_session(self, token_hash: str) -> None:
        self.sessions.pop(token_hash, None)

    def create_chat(
        self, *, title: str = "New chat", paper_id: int | None = None, user_id: str | None = None
    ) -> dict[str, Any]:
        cid = self._next_chat_id
        self._next_chat_id += 1
        chat = {
            "id": cid,
            "user_id": user_id,
            "title": title,
            "paper_id": paper_id,
            "message_count": 0,
            "created_at": "2026-11-27T00:00:00Z",
            "updated_at": "2026-11-27T00:00:00Z",
            "messages": [],
        }
        self.chats[cid] = chat
        return chat

    def list_chats(self, limit: int = 50, *, user_id: str | None = None) -> list[dict[str, Any]]:
        items = list(reversed(list(self.chats.values())))
        if user_id is not None:
            items = [c for c in items if c.get("user_id") == user_id]
        return items

    def get_chat(self, chat_id: int, *, user_id: str | None = None) -> dict[str, Any] | None:
        chat = self.chats.get(chat_id)
        if not chat:
            return None
        if user_id is not None and chat.get("user_id") != user_id:
            return None
        return chat


def test_email_domain_validation_and_password_hashing() -> None:
    assert (
        normalize_and_validate_email("  Gagan.Sharma@XYZUniversity.EDU.IN ")
        == "gagan.sharma@xyzuniversity.edu.in"
    )
    for bad in (
        "gagan@gmail.com",
        "student@xyz.edu.in",
        "user@sub.xyzuniversity.edu.in",
        "user@xyzuniversity.edu.in.evil.com",
        "invalid-email",
    ):
        with pytest.raises(ValueError):
            normalize_and_validate_email(bad)

    hashed = hash_password("secret-pass-123")
    assert hashed.startswith("scrypt$")
    assert verify_password("secret-pass-123", hashed) is True
    assert verify_password("wrong-pass", hashed) is False


def test_parse_university_email_extracts_name_dept_role_and_batch() -> None:
    p1 = parse_university_email("gagan.sharma@xyzuniversity.edu.in")
    assert p1["full_name"] == "Gagan Sharma"
    assert p1["university_id"] == "gagan.sharma"
    assert p1["role"] == "student"

    p2 = parse_university_email("2024btechcs012.priya.patel@xyzuniversity.edu.in")
    assert p2["full_name"] == "Priya Patel"
    assert p2["department"] == "CSE"
    assert p2["batch_year"] == 2024
    assert p2["university_id"] == "2024BTECHCS012"
    assert p2["role"] == "student"

    p3 = parse_university_email("dr.kavya.menon@xyzuniversity.edu.in")
    assert p3["full_name"] == "Kavya Menon"
    assert p3["role"] == "faculty"

    p4 = parse_university_email("gagant.eai24@xyzuniversity.edu.in")
    assert p4["full_name"] == "Gagant"
    assert p4["university_id"] == "EAI24"
    assert p4["department"] == "CSE"
    assert p4["batch_year"] == 2024


def test_local_auth_register_login_profile_edit_logout_and_chat_scope(tmp_path) -> None:
    cfg = Settings(
        data_dir=tmp_path / "data",
        papers_dir=tmp_path / "data" / "papers",
        library_inbox_dir=tmp_path / "data" / "library",
        auth_required=True,
    )
    app = create_app(cfg)
    stub_store = _StubLocalAuthStore()
    app.state.qa_pipeline.store = stub_store
    app.state.ingest_pipeline.store = stub_store

    client = TestClient(app)

    status_body = client.get("/auth/status").json()
    assert status_body["provider"] == "local_postgres"
    assert status_body["required_domain"] == "xyzuniversity.edu.in"

    # Non-university email must fail registration
    bad_reg = client.post(
        "/auth/register",
        json={"email": "gagant@gmail.com", "password": "password123"},
    )
    assert bad_reg.status_code == 422

    # Protected route rejects missing Bearer token when auth_required=True
    assert client.get("/chats").status_code == 401

    # Register with @xyzuniversity.edu.in immediately signs in
    reg = client.post(
        "/auth/register",
        json={"email": "gagant.eai24@xyzuniversity.edu.in", "password": "password123"},
    )
    assert reg.status_code == 200
    reg_data = reg.json()
    assert reg_data["access_token"]
    assert reg_data["profile"]["full_name"] == "Gagant"
    assert reg_data["profile"]["university_id"] == "EAI24"
    assert reg_data["profile"]["batch_year"] == 2024

    # Duplicate email returns 409 Conflict
    dup = client.post(
        "/auth/register",
        json={"email": "gagant.eai24@xyzuniversity.edu.in", "password": "password123"},
    )
    assert dup.status_code == 409

    # Wrong password fails with 401, right password succeeds
    assert (
        client.post(
            "/auth/login",
            json={"email": "gagant.eai24@xyzuniversity.edu.in", "password": "wrong"},
        ).status_code
        == 401
    )
    login = client.post(
        "/auth/login",
        json={"email": "gagant.eai24@xyzuniversity.edu.in", "password": "password123"},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Edit profile + update password
    edited = client.put(
        "/auth/profile",
        headers=headers,
        json={
            "full_name": "Gagan T",
            "university_id": "CU24EAI012",
            "role": "student",
            "department": "CSE",
            "batch_year": 2024,
            "interests": ["rag", "llm"],
            "bio": "Researching LLM systems.",
            "new_password": "newpassword123",
        },
    )
    assert edited.status_code == 200
    assert edited.json()["full_name"] == "Gagan T"
    assert client.get("/auth/profile", headers=headers).json()["interests"] == ["rag", "llm"]

    # Chat isolation by user_id
    chat = client.post("/chats", headers=headers, json={"title": "My Research Thread"}).json()
    assert len(client.get("/chats", headers=headers).json()) == 1

    other = client.post(
        "/auth/register",
        json={"email": "ananya.dmw24@xyzuniversity.edu.in", "password": "password123"},
    ).json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    assert client.get("/chats", headers=other_headers).json() == []
    assert client.get(f"/chats/{chat['id']}", headers=other_headers).status_code == 404

    # Logout revokes session token; new password logs back in cleanly
    assert client.post("/auth/logout", headers=headers).status_code == 200
    assert client.get("/auth/profile", headers=headers).status_code == 401
    relogin = client.post(
        "/auth/login",
        json={"email": "gagant.eai24@xyzuniversity.edu.in", "password": "newpassword123"},
    )
    assert relogin.status_code == 200
