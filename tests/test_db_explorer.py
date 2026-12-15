"""Tests for the read-only PostgreSQL Schema, PK/FK ERD & Data Explorer (`db_explorer`)."""

from __future__ import annotations

import os

from fastapi.testclient import TestClient
import psycopg
import pytest

from research_pipeline.config import Settings
from research_pipeline.ui.db_explorer import create_db_explorer_app, validate_readonly_sql


def test_validate_readonly_sql_blocks_mutations_and_multistatement() -> None:
    assert validate_readonly_sql("SELECT * FROM papers;") == "SELECT * FROM papers"
    assert validate_readonly_sql("WITH x AS (SELECT 1) SELECT * FROM x")

    for bad in (
        "DELETE FROM papers",
        "DROP TABLE user_profiles",
        "UPDATE user_profiles SET role='admin'",
        "SELECT 1; DROP TABLE papers",
        "INSERT INTO papers VALUES (1)",
    ):
        with pytest.raises(ValueError):
            validate_readonly_sql(bad)


def test_db_explorer_introspection_and_secret_redaction() -> None:
    db_url = os.getenv("DATABASE_URL") or Settings().database_url
    try:
        with psycopg.connect(db_url, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"Live PostgreSQL unreachable for db_explorer test: {exc}")

    app = create_db_explorer_app(Settings())
    client = TestClient(app)

    home = client.get("/")
    assert home.status_code == 200
    assert "Research Commons DB Explorer · XYZ University" in home.text

    schema = client.get("/api/db/schema")
    assert schema.status_code == 200
    data = schema.json()
    assert data["table_count"] >= 50
    assert data["view_count"] >= 4
    assert data["fk_count"] >= 80
    names = {t["name"] for t in data["tables"]}
    assert {"user_profiles", "papers", "friendships", "messages", "groups", "dim_paper"}.issubset(names)

    # Reject SQL mutations via /api/db/query
    assert client.post("/api/db/query", json={"sql": "DELETE FROM papers"}).status_code == 422

    # Sensitive credential hashes must be redacted in row browser & query output
    rows_resp = client.get("/api/db/tables/user_profiles/rows?limit=5")
    assert rows_resp.status_code == 200
    for row in rows_resp.json()["rows"]:
        if row.get("password_hash") is not None:
            assert row["password_hash"] == "[REDACTED]"

    # Reject unknown relation cleanly
    assert client.get("/api/db/tables/nonexistent_table_xyz/rows").status_code == 404
