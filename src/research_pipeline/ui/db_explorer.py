"""Interactive PostgreSQL Schema, PK/FK Relationship Diagram & Read-Only Table Explorer (port 8502)."""

from __future__ import annotations

import re
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from research_pipeline.config import Settings

_SENSITIVE_COLUMNS = {"password_hash", "token_hash"}

_DOMAIN_RULES: list[tuple[str, set[str]]] = [
    (
        "Star Schema Views",
        {"dim_department", "dim_member", "dim_paper", "fact_research_activity"},
    ),
    (
        "Auth & Profiles",
        {
            "user_profiles",
            "user_sessions",
            "interests",
            "user_interests",
            "user_followed_topics",
            "user_publications",
            "university_members",
            "member_follows",
            "alembic_version",
        },
    ),
    (
        "Social, DMs & Groups",
        {
            "friend_requests",
            "friendships",
            "user_blocks",
            "conversations",
            "conversation_participants",
            "messages",
            "message_attachments",
            "groups",
            "group_members",
            "group_join_requests",
            "group_invitations",
            "group_messages",
            "content_shares",
            "notifications",
        },
    ),
    (
        "Feed & Community",
        {
            "university_posts",
            "university_comments",
            "post_interests",
            "post_votes",
            "saved_posts",
            "post_views",
            "hidden_posts",
            "post_reports",
            "user_activity",
            "user_interest_scores",
            "feed_impressions",
            "recommendation_settings",
            "activity_events",
        },
    ),
    (
        "Library, Papers & RAG",
        {
            "papers",
            "passages",
            "document_access",
            "document_pages",
            "library_saves",
            "university_library_items",
            "library_collections",
            "user_saved_items",
            "collection_items",
            "paper_citations",
            "chats",
            "chat_messages",
        },
    ),
    (
        "Mining, Search & Analytics",
        {
            "external_catalog_records",
            "external_search_cache",
            "rss_articles",
            "author_mentions",
            "dedup_clusters",
            "dedup_record_links",
            "author_entities",
            "paper_graph_metrics",
            "user_search_history",
            "paper_cosave_associations",
            "trend_snapshots",
            "monitoring_alerts",
        },
    ),
]


def _classify_domain(name: str, table_type: str) -> str:
    if "VIEW" in table_type.upper():
        return "Star Schema Views"
    for dom, names in _DOMAIN_RULES:
        if name in names:
            return dom
    return "Other"


def _sanitize_cell_value(col_name: str, val: Any) -> Any:
    if col_name.lower() in _SENSITIVE_COLUMNS and val is not None:
        return "[REDACTED]"
    if isinstance(val, list) and len(val) > 32 and all(isinstance(x, (int, float)) for x in val[:10]):
        preview = ", ".join(f"{x:.3f}" for x in val[:4])
        return f"[vector({len(val)}): {preview}, ...]"
    if isinstance(val, (bytes, bytearray, memoryview)):
        return f"<{len(val)} bytes>"
    if hasattr(val, "isoformat"):
        return val.isoformat()
    if isinstance(val, str) and val.startswith("[") and len(val) > 800 and val.count(",") > 100:
        # pgvector serialized text vector string
        parts = val[1:80].split(",")[:4]
        return f"[vector: {', '.join(parts)}, ...]"
    return val


def validate_readonly_sql(sql: str) -> str:
    """Validate that user SQL is a single read-only SELECT/WITH/SHOW/EXPLAIN query."""
    cleaned = re.sub(r"--[^\n]*", "", sql or "")
    cleaned = re.sub(r"/\*.*?\*/", "", cleaned, flags=re.S).strip()
    if not cleaned:
        raise ValueError("Enter a SQL query.")
    # Allow single optional trailing semicolon only
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].strip()
    if ";" in cleaned:
        raise ValueError("Only a single SQL statement is allowed in read-only explorer mode.")
    first_word = cleaned.split(None, 1)[0].upper()
    if first_word not in {"SELECT", "WITH", "SHOW", "EXPLAIN"}:
        raise ValueError("Only read-only SELECT, WITH, SHOW, or EXPLAIN queries are permitted.")
    forbidden = re.search(
        r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|COPY|CALL|DO)\b",
        cleaned,
        flags=re.IGNORECASE,
    )
    if forbidden:
        raise ValueError(f"Keyword {forbidden.group(1).upper()} is blocked in read-only explorer.")
    return cleaned


def introspect_database_schema(database_url: str) -> dict[str, Any]:
    """Query PostgreSQL system catalogs for all tables, views, columns, PKs, FKs, indexes & row counts."""
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT version() AS ver, current_database() AS db, pg_size_pretty(pg_database_size(current_database())) AS db_size")
            meta = dict(cur.fetchone() or {})

            cur.execute(
                """
                SELECT table_name, table_type
                FROM information_schema.tables
                WHERE table_schema = 'public'
                ORDER BY table_type, table_name
                """
            )
            relations = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT
                    c.relname AS table_name,
                    a.attnum AS ordinal,
                    a.attname AS column_name,
                    pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type,
                    NOT a.attnotnull AS is_nullable,
                    pg_get_expr(d.adbin, d.adrelid) AS column_default
                FROM pg_catalog.pg_class c
                INNER JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                INNER JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
                LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
                WHERE n.nspname = 'public'
                  AND c.relkind IN ('r', 'p', 'v', 'm')
                  AND a.attnum > 0
                  AND NOT a.attisdropped
                ORDER BY c.relname, a.attnum
                """
            )
            cols_by_table: dict[str, list[dict[str, Any]]] = {}
            for r in cur.fetchall():
                cols_by_table.setdefault(r["table_name"], []).append(dict(r))

            # Constraints: PK ('p'), FK ('f'), Unique ('u'), Check ('c')
            cur.execute(
                """
                SELECT
                    con.conname AS constraint_name,
                    con.contype AS constraint_type,
                    src_cls.relname AS table_name,
                    pg_get_constraintdef(con.oid) AS definition,
                    ARRAY(
                        SELECT att.attname
                        FROM unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord)
                        JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = k.attnum
                        ORDER BY k.ord
                    ) AS source_columns,
                    tgt_cls.relname AS target_table,
                    ARRAY(
                        SELECT att.attname
                        FROM unnest(con.confkey) WITH ORDINALITY AS k(attnum, ord)
                        JOIN pg_attribute att ON att.attrelid = con.confrelid AND att.attnum = k.attnum
                        ORDER BY k.ord
                    ) AS target_columns,
                    CASE con.confdeltype
                        WHEN 'a' THEN 'NO ACTION'
                        WHEN 'r' THEN 'RESTRICT'
                        WHEN 'c' THEN 'CASCADE'
                        WHEN 'n' THEN 'SET NULL'
                        WHEN 'd' THEN 'SET DEFAULT'
                        ELSE ''
                    END AS on_delete
                FROM pg_constraint con
                INNER JOIN pg_class src_cls ON src_cls.oid = con.conrelid
                INNER JOIN pg_namespace src_ns ON src_ns.oid = src_cls.relnamespace
                LEFT JOIN pg_class tgt_cls ON tgt_cls.oid = con.confrelid
                WHERE src_ns.nspname = 'public'
                  AND con.contype IN ('p', 'f', 'u', 'c')
                ORDER BY src_cls.relname, con.contype, con.conname
                """
            )
            constraints_rows = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT
                    t.relname AS table_name,
                    i.relname AS index_name,
                    ix.indisunique AS is_unique,
                    ix.indisprimary AS is_primary,
                    am.amname AS access_method,
                    pg_get_indexdef(ix.indexrelid) AS definition
                FROM pg_index ix
                INNER JOIN pg_class t ON t.oid = ix.indrelid
                INNER JOIN pg_class i ON i.oid = ix.indexrelid
                INNER JOIN pg_namespace n ON n.oid = t.relnamespace
                INNER JOIN pg_am am ON am.oid = i.relam
                WHERE n.nspname = 'public'
                ORDER BY t.relname, i.relname
                """
            )
            indexes_by_table: dict[str, list[dict[str, Any]]] = {}
            for r in cur.fetchall():
                indexes_by_table.setdefault(r["table_name"], []).append(dict(r))

            # View SQL definitions
            cur.execute(
                """
                SELECT table_name, view_definition
                FROM information_schema.views
                WHERE table_schema = 'public'
                """
            )
            view_defs = {r["table_name"]: r["view_definition"] for r in cur.fetchall()}

            pk_cols: dict[str, set[str]] = {}
            uq_cols: dict[str, set[str]] = {}
            constraints_by_table: dict[str, list[dict[str, Any]]] = {}
            fk_edges: list[dict[str, Any]] = []
            fk_by_src_col: dict[tuple[str, str], list[dict[str, Any]]] = {}
            incoming_by_table: dict[str, list[dict[str, Any]]] = {}
            outgoing_by_table: dict[str, list[dict[str, Any]]] = {}

            for con in constraints_rows:
                tname = con["table_name"]
                ctype = con["constraint_type"]
                src_cols = list(con.get("source_columns") or [])
                tgt_cols = list(con.get("target_columns") or [])
                constraints_by_table.setdefault(tname, []).append(
                    {
                        "name": con["constraint_name"],
                        "type": {"p": "PRIMARY KEY", "f": "FOREIGN KEY", "u": "UNIQUE", "c": "CHECK"}[ctype],
                        "columns": src_cols,
                        "definition": con["definition"],
                    }
                )
                if ctype == "p":
                    pk_cols.setdefault(tname, set()).update(src_cols)
                elif ctype == "u":
                    uq_cols.setdefault(tname, set()).update(src_cols)
                elif ctype == "f" and con.get("target_table"):
                    for idx, scol in enumerate(src_cols):
                        tcol = tgt_cols[idx] if idx < len(tgt_cols) else (tgt_cols[0] if tgt_cols else "id")
                        edge = {
                            "id": f"{con['constraint_name']}:{scol}",
                            "constraint_name": con["constraint_name"],
                            "source_table": tname,
                            "source_column": scol,
                            "target_table": con["target_table"],
                            "target_column": tcol,
                            "on_delete": con.get("on_delete") or "NO ACTION",
                        }
                        fk_edges.append(edge)
                        fk_by_src_col.setdefault((tname, scol), []).append(edge)
                        outgoing_by_table.setdefault(tname, []).append(edge)
                        incoming_by_table.setdefault(con["target_table"], []).append(edge)

            # Exact live row counts for all tables/views
            tables_out: list[dict[str, Any]] = []
            for rel in relations:
                name = rel["table_name"]
                ttype = rel["table_type"]
                quoted = f'"{name.replace(chr(34), "")}"'
                try:
                    cur.execute(f"SELECT COUNT(*) AS cnt FROM {quoted}")
                    row_count = int((cur.fetchone() or {}).get("cnt") or 0)
                except Exception:
                    row_count = 0

                hydrated_cols = []
                for col in cols_by_table.get(name, []):
                    cname = col["column_name"]
                    hydrated_cols.append(
                        {
                            "ordinal": int(col["ordinal"]),
                            "name": cname,
                            "data_type": col["data_type"],
                            "is_nullable": bool(col["is_nullable"]),
                            "default": col.get("column_default"),
                            "is_pk": cname in pk_cols.get(name, set()),
                            "is_unique": cname in uq_cols.get(name, set()),
                            "fk_refs": fk_by_src_col.get((name, cname), []),
                        }
                    )

                tables_out.append(
                    {
                        "name": name,
                        "table_type": "VIEW" if "VIEW" in ttype.upper() else "TABLE",
                        "domain": _classify_domain(name, ttype),
                        "row_count": row_count,
                        "columns": hydrated_cols,
                        "pk_columns": sorted(pk_cols.get(name, set())),
                        "outgoing_fks": outgoing_by_table.get(name, []),
                        "incoming_fks": incoming_by_table.get(name, []),
                        "constraints": constraints_by_table.get(name, []),
                        "indexes": indexes_by_table.get(name, []),
                        "view_definition": view_defs.get(name),
                    }
                )

    return {
        "database": meta.get("db") or "research_knowledge",
        "pg_version": str(meta.get("ver") or "").split(",")[0],
        "db_size": meta.get("db_size") or "",
        "table_count": sum(1 for t in tables_out if t["table_type"] == "TABLE"),
        "view_count": sum(1 for t in tables_out if t["table_type"] == "VIEW"),
        "fk_count": len(fk_edges),
        "index_count": sum(len(t["indexes"]) for t in tables_out),
        "tables": tables_out,
        "edges": fk_edges,
    }


def fetch_table_rows(
    database_url: str,
    *,
    table_name: str,
    limit: int = 50,
    offset: int = 0,
    search: str | None = None,
) -> dict[str, Any]:
    """Fetch paginated read-only rows for an existing public table or view with secret column redaction."""
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public' AND table_name = %s
                """,
                (table_name,),
            )
            found = cur.fetchone()
            if not found:
                raise LookupError(f"Relation '{table_name}' does not exist in public schema.")

            quoted = f'"{table_name.replace(chr(34), "")}"'
            cur.execute(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = %s
                ORDER BY ordinal_position
                """,
                (table_name,),
            )
            columns = [r["column_name"] for r in cur.fetchall()]

            where_sql = ""
            params: list[Any] = []
            if search and search.strip():
                # Text search over non-sensitive non-vector columns
                safe_cols = [c for c in columns if c.lower() not in _SENSITIVE_COLUMNS and c != "embedding"]
                if safe_cols:
                    like = f"%{search.strip().lower()}%"
                    clauses = [f'LOWER(COALESCE("{c}"::text, \'\')) LIKE %s' for c in safe_cols[:12]]
                    where_sql = " WHERE (" + " OR ".join(clauses) + ")"
                    params.extend([like] * len(clauses))

            cur.execute(f"SELECT COUNT(*) AS cnt FROM {quoted}{where_sql}", tuple(params))
            total = int((cur.fetchone() or {}).get("cnt") or 0)

            order_col = f'"{columns[0]}" DESC' if columns else "1"
            cur.execute(
                f"SELECT * FROM {quoted}{where_sql} ORDER BY {order_col} LIMIT %s OFFSET %s",
                tuple([*params, limit, offset]),
            )
            raw_rows = cur.fetchall()
            rows = [
                {k: _sanitize_cell_value(k, v) for k, v in dict(r).items()}
                for r in raw_rows
            ]
    return {
        "table_name": table_name,
        "columns": columns,
        "total": total,
        "limit": limit,
        "offset": offset,
        "rows": rows,
    }


def run_readonly_query(database_url: str, *, sql: str, limit: int = 200) -> dict[str, Any]:
    """Execute a validated read-only query inside a READ ONLY PostgreSQL transaction."""
    cleaned = validate_readonly_sql(sql)
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SET LOCAL statement_timeout = '5000'")
            cur.execute(cleaned)
            if cur.description is None:
                return {"columns": [], "rows": [], "row_count": 0}
            cols = [desc.name for desc in cur.description]
            fetched = cur.fetchmany(limit)
            rows = [{k: _sanitize_cell_value(k, v) for k, v in dict(r).items()} for r in fetched]
            return {
                "columns": cols,
                "rows": rows,
                "row_count": len(rows),
                "truncated": len(rows) >= limit,
            }


class SqlQueryRequest(BaseModel):
    sql: str = Field(min_length=3, max_length=8000)


_EXPLORER_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Research Commons DB Explorer (XYZ University) — PK / FK Schema & Live Data</title>
<style>
  :root {
    color-scheme: dark;
    --bg: #09090b;
    --panel: #111115;
    --card: #16161c;
    --card2: #1d1d25;
    --border: rgba(255,255,255,0.09);
    --border-strong: rgba(255,255,255,0.18);
    --text: #f4f4f5;
    --muted: #a1a1aa;
    --soft: #71717a;
    --gold: #e2b33b;
    --pk: #34d399;
    --fk: #38bdf8;
    --violet: #a78bfa;
    --danger: #f87171;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; height: 100%; background: var(--bg); color: var(--text); font-family: Inter, system-ui, -apple-system, sans-serif; }
  .shell { display: grid; grid-template-rows: 58px 1fr; height: 100vh; }
  .topbar { display: flex; align-items: center; justify-content: space-between; padding: 0 18px; background: var(--panel); border-bottom: 1px solid var(--border); gap: 12px; }
  .brand { display: flex; align-items: center; gap: 10px; font-weight: 700; font-size: 15px; }
  .pill { display: inline-flex; align-items: center; gap: 5px; padding: 4px 10px; border-radius: 999px; font-size: 11.5px; border: 1px solid var(--border); background: rgba(255,255,255,0.03); color: var(--muted); white-space: nowrap; }
  .pill.pk { color: var(--pk); border-color: rgba(52,211,153,0.35); background: rgba(52,211,153,0.08); }
  .pill.fk { color: var(--fk); border-color: rgba(56,189,248,0.35); background: rgba(56,189,248,0.08); }
  .pill.gold { color: var(--gold); border-color: rgba(226,179,59,0.4); background: rgba(226,179,59,0.08); }
  .btn { padding: 6px 11px; border-radius: 9px; border: 1px solid var(--border); background: var(--card2); color: var(--text); cursor: pointer; font-size: 12px; font-weight: 500; white-space: nowrap; }
  .btn:hover { border-color: var(--gold); }
  .btn.active { background: var(--text); color: #09090b; border-color: var(--text); font-weight: 700; }
  .main { display: grid; grid-template-columns: 280px 1fr; min-height: 0; }
  .sidebar { background: var(--panel); border-right: 1px solid var(--border); display: flex; flex-direction: column; min-height: 0; }
  .side-search { padding: 10px 12px; border-bottom: 1px solid var(--border); }
  .input { width: 100%; padding: 8px 10px; border-radius: 9px; border: 1px solid var(--border); background: var(--bg); color: var(--text); font-size: 13px; outline: none; }
  .input:focus { border-color: var(--gold); }
  .side-list { overflow-y: auto; flex: 1; padding: 8px; }
  .dom-head { font-size: 10.5px; text-transform: uppercase; letter-spacing: 0.06em; color: var(--gold); padding: 11px 8px 4px; font-weight: 700; }
  .side-item { width: 100%; text-align: left; border: 1px solid transparent; background: transparent; color: var(--text); padding: 6px 9px; border-radius: 8px; cursor: pointer; display: flex; justify-content: space-between; align-items: center; gap: 6px; font-size: 12.2px; }
  .side-item:hover { background: var(--card2); }
  .side-item.selected { background: rgba(226,179,59,0.12); border-color: rgba(226,179,59,0.45); }
  .content { display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
  .toolbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 9px 14px; border-bottom: 1px solid var(--border); background: var(--panel); }
  .chips { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
  .erd-body { flex: 1; display: grid; grid-template-columns: 1fr 310px; min-height: 0; }
  .erd-body.no-drawer { grid-template-columns: 1fr; }
  .canvas-wrap { position: relative; overflow: hidden; background: radial-gradient(circle at 18px 18px, rgba(255,255,255,0.045) 1px, transparent 0); background-size: 24px 24px; cursor: grab; }
  .canvas-wrap:active { cursor: grabbing; }
  .world { position: absolute; left: 0; top: 0; transform-origin: 0 0; }
  svg.erd-lines { position: absolute; left: 0; top: 0; pointer-events: none; overflow: visible; }
  .swimlane-label { position: absolute; padding: 6px 14px; border-radius: 10px; background: rgba(226,179,59,0.09); border: 1px solid rgba(226,179,59,0.28); color: var(--gold); font-size: 12.5px; font-weight: 700; letter-spacing: 0.03em; text-transform: uppercase; pointer-events: none; }
  .node { position: absolute; width: 286px; background: var(--card); border: 1px solid var(--border-strong); border-radius: 12px; box-shadow: 0 8px 24px rgba(0,0,0,0.48); overflow: hidden; transition: opacity 0.14s, border-color 0.14s; user-select: none; }
  .node.dimmed { opacity: 0.24; }
  .node.selected { border-color: var(--gold); box-shadow: 0 0 0 2px rgba(226,179,59,0.4), 0 14px 32px rgba(0,0,0,0.72); z-index: 6; }
  .node.neighbor { border-color: var(--fk); z-index: 4; }
  .node-head { height: 38px; padding: 0 10px; background: var(--card2); border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; cursor: grab; gap: 6px; }
  .node-title { font-weight: 700; font-size: 12.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .node-cols { padding: 4px 0; max-height: 224px; overflow-y: auto; scrollbar-width: thin; }
  .col-row { height: 22px; display: grid; grid-template-columns: 46px minmax(0, 1fr) auto; align-items: center; padding: 0 9px; font-size: 11.4px; gap: 6px; }
  .col-row:hover { background: rgba(255,255,255,0.045); }
  .col-key { display: flex; align-items: center; gap: 3px; font-size: 9.5px; font-weight: 700; letter-spacing: 0.02em; }
  .k-pk { padding: 1px 4px; border-radius: 4px; background: rgba(52,211,153,0.16); color: var(--pk); }
  .k-fk { padding: 1px 4px; border-radius: 4px; background: rgba(56,189,248,0.16); color: var(--fk); }
  .col-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-family: ui-monospace, monospace; }
  .col-type { color: var(--soft); font-size: 10.5px; font-family: ui-monospace, monospace; text-align: right; }
  .node-foot { height: 26px; padding: 0 10px; border-top: 1px solid var(--border); background: rgba(255,255,255,0.02); display: flex; justify-content: space-between; align-items: center; font-size: 10.5px; color: var(--muted); }
  .erd-drawer { background: var(--panel); border-left: 1px solid var(--border); overflow-y: auto; padding: 14px; display: flex; flex-direction: column; gap: 12px; }
  .drawer-box { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px; }
  .fk-chip { width: 100%; text-align: left; display: flex; justify-content: space-between; align-items: center; gap: 6px; padding: 6px 8px; margin-top: 6px; border-radius: 8px; border: 1px solid var(--border); background: var(--card2); color: var(--text); cursor: pointer; font-size: 11.8px; }
  .fk-chip:hover { border-color: var(--fk); }
  .panel-scroll { flex: 1; overflow: auto; padding: 18px; }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }
  th { color: var(--muted); font-size: 11.5px; background: var(--card2); position: sticky; top: 0; }
  tr:hover td { background: rgba(255,255,255,0.025); }
  .link-btn { background: none; border: none; color: var(--fk); cursor: pointer; padding: 0; font-size: 12.5px; text-decoration: underline; }
  .link-btn:hover { color: var(--gold); }
  .sql-box { width: 100%; min-height: 110px; background: var(--bg); color: var(--text); border: 1px solid var(--border); border-radius: 10px; padding: 10px; font-family: ui-monospace, monospace; font-size: 12.5px; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px; margin-bottom: 14px; }
</style>
</head>
<body>
<div class="shell">
  <header class="topbar">
    <div class="brand">
      <span style="color:var(--gold)">◆</span>
      <span>Research Commons DB Explorer · XYZ University</span>
      <span id="metaBadges" style="display:flex;gap:6px;flex-wrap:wrap;"></span>
    </div>
    <div class="chips">
      <button class="btn active" id="tabErd" onclick="setMode('erd')">Visual ERD (PK / FK Links)</button>
      <button class="btn" id="tabLinks" onclick="setMode('links')">All FK Connections</button>
      <button class="btn" id="tabInspector" onclick="setMode('inspector')">Table Schema &amp; Rows</button>
      <button class="btn" id="tabSql" onclick="setMode('sql')">Read-Only SQL</button>
    </div>
  </header>

  <div class="main">
    <aside class="sidebar">
      <div class="side-search">
        <input class="input" id="sideFilter" placeholder="Filter 60 tables & 4 views..." oninput="renderSidebar()" />
      </div>
      <div class="side-list" id="sideList">Loading schema...</div>
    </aside>

    <section class="content" id="mainContent"></section>
  </div>
</div>

<script>
const CARD_W = 286;
const GAP_X = 72;
const GAP_Y = 40;
const DOMAIN_ORDER = [
  'Auth & Profiles',
  'Social, DMs & Groups',
  'Feed & Community',
  'Library, Papers & RAG',
  'Mining, Search & Analytics',
  'Star Schema Views',
  'Other',
];

let SCHEMA = null;
let MODE = 'erd';
let DOMAIN_FILTER = 'ALL';
let SHOW_ALL_EDGES = false;
let SELECTED_TABLE = null;
let INSPECT_SUB = 'columns';
let ZOOM = 0.86;
let PAN = { x: 24, y: 24 };
let POSITIONS = {};
let SWIMLANES = [];
let WORLD_BOUNDS = { w: 1800, h: 1200 };
let TABLE_ROWS = null;
let ROW_PAGE = { limit: 50, offset: 0, search: '' };

function compactType(dt) {
  return String(dt || '')
    .replace('timestamp with time zone', 'timestamptz')
    .replace('character varying', 'varchar')
    .replace('double precision', 'float8');
}

function estimateCardHeight(t) {
  const colsH = Math.min(224, Math.max(22, (t.columns || []).length * 22) + 8);
  return 38 + colsH + 26;
}

function computeLayout(tables) {
  POSITIONS = {};
  SWIMLANES = [];
  const byDomain = {};
  for (const t of tables) {
    (byDomain[t.domain] = byDomain[t.domain] || []).push(t);
  }
  const cols = Math.min(4, Math.max(2, tables.length <= 4 ? tables.length : (tables.length <= 9 ? 3 : 4)));
  let yCursor = 24;
  let maxX = 400;

  for (const dom of DOMAIN_ORDER) {
    const list = (byDomain[dom] || []).slice().sort((a, b) => {
      const la = (a.incoming_fks.length + a.outgoing_fks.length);
      const lb = (b.incoming_fks.length + b.outgoing_fks.length);
      return lb - la || a.name.localeCompare(b.name);
    });
    if (!list.length) continue;

    SWIMLANES.push({ domain: dom, count: list.length, x: 28, y: yCursor });
    yCursor += 42;

    const rowCount = Math.ceil(list.length / cols);
    for (let r = 0; r < rowCount; r++) {
      const slice = list.slice(r * cols, (r + 1) * cols);
      let rowMaxH = 0;
      slice.forEach((t, c) => {
        const x = 28 + c * (CARD_W + GAP_X);
        const h = estimateCardHeight(t);
        rowMaxH = Math.max(rowMaxH, h);
        POSITIONS[t.name] = { x, y: yCursor, h };
        maxX = Math.max(maxX, x + CARD_W + 60);
      });
      yCursor += rowMaxH + GAP_Y;
    }
    yCursor += 22;
  }
  WORLD_BOUNDS = { w: Math.max(1200, maxX), h: Math.max(700, yCursor + 60) };
}

function getVisibleTables() {
  if (!SCHEMA) return [];
  return SCHEMA.tables.filter((t) => DOMAIN_FILTER === 'ALL' || t.domain === DOMAIN_FILTER);
}

function fitToScreen() {
  const wrap = document.getElementById('erdCanvasWrap');
  if (!wrap) return;
  const vw = wrap.clientWidth || 900;
  const vh = wrap.clientHeight || 620;
  const vis = getVisibleTables();
  if (!vis.length) return;
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const t of vis) {
    const p = POSITIONS[t.name];
    if (!p) continue;
    minX = Math.min(minX, p.x);
    minY = Math.min(minY, p.y - 42);
    maxX = Math.max(maxX, p.x + CARD_W);
    maxY = Math.max(maxY, p.y + p.h);
  }
  const bw = Math.max(300, maxX - minX);
  const bh = Math.max(200, maxY - minY);
  const fitZoom = Math.min(1.05, Math.max(0.32, Math.min((vw - 60) / bw, (vh - 60) / bh)));
  ZOOM = Number(fitZoom.toFixed(2));
  PAN = {
    x: Math.round((vw - bw * ZOOM) / 2 - minX * ZOOM),
    y: Math.max(16, Math.round(24 - minY * ZOOM)),
  };
  applyTransform();
}

function applyTransform() {
  const w = document.getElementById('erdWorld');
  if (w) w.style.transform = `translate(${PAN.x}px,${PAN.y}px) scale(${ZOOM})`;
  const zLbl = document.getElementById('zoomPct');
  if (zLbl) zLbl.textContent = `${Math.round(ZOOM * 100)}%`;
}

async function boot() {
  const res = await fetch('/api/db/schema');
  SCHEMA = await res.json();
  document.getElementById('metaBadges').innerHTML = `
    <span class="pill gold">${SCHEMA.database} (${SCHEMA.db_size})</span>
    <span class="pill pk">${SCHEMA.table_count} Tables · ${SCHEMA.view_count} Views</span>
    <span class="pill fk">${SCHEMA.fk_count} FK Links · ${SCHEMA.index_count} Indexes</span>
  `;
  const hasUsers = SCHEMA.tables.find((t) => t.name === 'user_profiles');
  SELECTED_TABLE = hasUsers ? 'user_profiles' : (SCHEMA.tables[0]?.name || null);
  computeLayout(getVisibleTables());
  renderSidebar();
  renderMain();
  setTimeout(fitToScreen, 40);
}

function setDomainFilter(dom) {
  DOMAIN_FILTER = dom;
  const vis = getVisibleTables();
  computeLayout(vis);
  if (SELECTED_TABLE && !vis.some((t) => t.name === SELECTED_TABLE)) {
    SELECTED_TABLE = vis[0]?.name || null;
  }
  renderSidebar();
  renderMain();
  setTimeout(fitToScreen, 30);
}

function setMode(m) {
  MODE = m;
  ['Erd', 'Links', 'Inspector', 'Sql'].forEach((k) => {
    const el = document.getElementById('tab' + k);
    if (el) el.classList.toggle('active', k.toLowerCase() === m);
  });
  if (m === 'inspector' && SELECTED_TABLE) loadTableRows(SELECTED_TABLE);
  else {
    renderMain();
    if (m === 'erd') setTimeout(fitToScreen, 30);
  }
}

function selectTable(name, openInspector = false) {
  const tbl = SCHEMA?.tables.find((t) => t.name === name);
  if (tbl && DOMAIN_FILTER !== 'ALL' && tbl.domain !== DOMAIN_FILTER && !openInspector) {
    DOMAIN_FILTER = 'ALL';
    computeLayout(getVisibleTables());
  }
  SELECTED_TABLE = name;
  ROW_PAGE = { limit: 50, offset: 0, search: '' };
  renderSidebar();
  if (openInspector) {
    MODE = 'inspector';
    ['Erd', 'Links', 'Inspector', 'Sql'].forEach((k) => {
      document.getElementById('tab' + k).classList.toggle('active', k.toLowerCase() === 'inspector');
    });
    loadTableRows(name);
  } else {
    if (MODE === 'inspector') loadTableRows(name);
    else renderMain();
  }
}

async function loadTableRows(name) {
  const qs = new URLSearchParams({ limit: ROW_PAGE.limit, offset: ROW_PAGE.offset });
  if (ROW_PAGE.search) qs.set('search', ROW_PAGE.search);
  const res = await fetch(`/api/db/tables/${encodeURIComponent(name)}/rows?${qs}`);
  TABLE_ROWS = await res.json();
  renderMain();
}

function renderSidebar() {
  if (!SCHEMA) return;
  const q = (document.getElementById('sideFilter').value || '').trim().toLowerCase();
  const byDom = {};
  for (const t of SCHEMA.tables) {
    if (q && !t.name.toLowerCase().includes(q) && !t.domain.toLowerCase().includes(q)) continue;
    (byDom[t.domain] = byDom[t.domain] || []).push(t);
  }
  let html = '';
  for (const [dom, list] of Object.entries(byDom)) {
    html += `<div class="dom-head">${dom} (${list.length})</div>`;
    for (const t of list) {
      const sel = t.name === SELECTED_TABLE ? 'selected' : '';
      const links = t.outgoing_fks.length + t.incoming_fks.length;
      html += `<button class="side-item ${sel}" onclick="selectTable('${t.name}', MODE==='inspector')">
        <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${t.table_type === 'VIEW' ? '👁 ' : ''}${t.name}</span>
        <span style="color:var(--muted);font-size:11px;flex-shrink:0;">${t.row_count}r · ${links}L</span>
      </button>`;
    }
  }
  document.getElementById('sideList').innerHTML = html || '<div style="padding:14px;color:var(--muted)">No matching tables.</div>';
}

function renderMain() {
  if (!SCHEMA) return;
  const host = document.getElementById('mainContent');
  if (MODE === 'erd') renderErd(host);
  else if (MODE === 'links') renderAllLinks(host);
  else if (MODE === 'inspector') renderInspector(host);
  else renderSqlConsole(host);
}

function buildEdgeSvgPaths(visibleNames) {
  const tableMap = Object.fromEntries(SCHEMA.tables.map((t) => [t.name, t]));
  let out = `
    <defs>
      <marker id="arr-muted" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="rgba(161,161,170,0.45)" />
      </marker>
      <marker id="arr-fk" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="#38bdf8" />
      </marker>
      <marker id="arr-pk" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="#e2b33b" />
      </marker>
    </defs>`;

  for (const e of SCHEMA.edges) {
    if (!visibleNames.has(e.source_table) || !visibleNames.has(e.target_table)) continue;
    const isOut = SELECTED_TABLE && e.source_table === SELECTED_TABLE;
    const isIn = SELECTED_TABLE && e.target_table === SELECTED_TABLE;
    const isActive = isOut || isIn;
    if (!SHOW_ALL_EDGES && SELECTED_TABLE && !isActive) continue;

    const p1 = POSITIONS[e.source_table];
    const p2 = POSITIONS[e.target_table];
    if (!p1 || !p2) continue;

    const srcTbl = tableMap[e.source_table];
    const tgtTbl = tableMap[e.target_table];
    const srcIdx = Math.max(0, srcTbl ? srcTbl.columns.findIndex((c) => c.name === e.source_column) : 0);
    const tgtIdx = Math.max(0, tgtTbl ? tgtTbl.columns.findIndex((c) => c.name === e.target_column) : 0);
    const y1 = p1.y + Math.min(p1.h - 30, 48 + srcIdx * 22);
    const y2 = p2.y + Math.min(p2.h - 30, 48 + tgtIdx * 22);

    let d = '';
    if (e.source_table === e.target_table) {
      // Self-referential FK loop neatly along right edge
      const rx = p1.x + CARD_W;
      d = `M ${rx} ${y1} C ${rx + 48} ${y1}, ${rx + 48} ${y2}, ${rx} ${y2}`;
    } else if (p2.x >= p1.x + CARD_W - 10) {
      // Target is to the right
      const x1 = p1.x + CARD_W;
      const x2 = p2.x;
      const dx = Math.max(45, (x2 - x1) * 0.45);
      d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
    } else if (p2.x + CARD_W <= p1.x + 10) {
      // Target is to the left
      const x1 = p1.x;
      const x2 = p2.x + CARD_W;
      const dx = Math.max(45, (x1 - x2) * 0.45);
      d = `M ${x1} ${y1} C ${x1 - dx} ${y1}, ${x2 + dx} ${y2}, ${x2} ${y2}`;
    } else {
      // Same column vertical connection: route cleanly through right gutter channel
      const x1 = p1.x + CARD_W;
      const x2 = p2.x + CARD_W;
      const gx = Math.max(x1, x2) + 46;
      d = `M ${x1} ${y1} C ${gx} ${y1}, ${gx} ${y2}, ${x2} ${y2}`;
    }

    const stroke = isOut ? '#38bdf8' : (isIn ? '#e2b33b' : 'rgba(161,161,170,0.28)');
    const marker = isOut ? 'url(#arr-fk)' : (isIn ? 'url(#arr-pk)' : 'url(#arr-muted)');
    const width = isActive ? 2.4 : 1.1;
    out += `<path d="${d}" fill="none" stroke="${stroke}" stroke-width="${width}" marker-end="${marker}" />`;
  }
  return out;
}

function renderErd(host) {
  const domains = ['ALL', ...DOMAIN_ORDER.filter((d) => SCHEMA.tables.some((t) => t.domain === d))];
  const visibleTables = getVisibleTables();
  const visibleNames = new Set(visibleTables.map((t) => t.name));

  const neighbors = new Set();
  if (SELECTED_TABLE) {
    neighbors.add(SELECTED_TABLE);
    for (const e of SCHEMA.edges) {
      if (e.source_table === SELECTED_TABLE) neighbors.add(e.target_table);
      if (e.target_table === SELECTED_TABLE) neighbors.add(e.source_table);
    }
  }

  let swimHtml = '';
  for (const sw of SWIMLANES) {
    swimHtml += `<div class="swimlane-label" style="left:${sw.x}px;top:${sw.y}px">${sw.domain} · ${sw.count} ${sw.domain === 'Star Schema Views' ? 'views' : 'tables'}</div>`;
  }

  let nodesHtml = '';
  for (const t of visibleTables) {
    const pos = POSITIONS[t.name] || { x: 28, y: 24, h: 160 };
    const isSel = t.name === SELECTED_TABLE;
    const isNb = SELECTED_TABLE && !isSel && neighbors.has(t.name);
    const dim = SELECTED_TABLE && !neighbors.has(t.name) ? 'dimmed' : '';
    let colsHtml = '';
    for (const c of t.columns) {
      const fk = c.fk_refs && c.fk_refs[0];
      const keyTags = `${c.is_pk ? '<span class="k-pk">PK</span>' : ''}${fk ? `<span class="k-fk" title="FK → ${fk.target_table}.${fk.target_column} (${fk.on_delete})">FK</span>` : ''}`;
      const titleTip = fk ? `${c.name}: ${c.data_type} → FK references ${fk.target_table}.${fk.target_column}` : `${c.name}: ${c.data_type}`;
      colsHtml += `<div class="col-row" title="${titleTip}">
        <span class="col-key">${keyTags || '<span style="color:var(--soft)">•</span>'}</span>
        <span class="col-name">${c.name}</span>
        <span class="col-type">${compactType(c.data_type)}</span>
      </div>`;
    }
    const pkSummary = t.pk_columns.length ? `🔑 ${t.pk_columns.join(', ')}` : '👁 View';
    nodesHtml += `
      <div class="node ${isSel ? 'selected' : ''} ${isNb ? 'neighbor' : ''} ${dim}"
           style="left:${pos.x}px;top:${pos.y}px"
           data-table="${t.name}"
           onmousedown="startDragNode(event, '${t.name}')">
        <div class="node-head" onclick="selectTable('${t.name}', false)" ondblclick="selectTable('${t.name}', true)">
          <span class="node-title" title="${t.name} (Click for links · Double-click for rows)">${t.table_type==='VIEW'?'👁 ':''}${t.name}</span>
          <span class="pill" style="padding:1px 6px;font-size:10px;">${t.row_count}r</span>
        </div>
        <div class="node-cols">${colsHtml}</div>
        <div class="node-foot">
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:155px">${pkSummary}</span>
          <span>↗${t.outgoing_fks.length} · ↙${t.incoming_fks.length}</span>
        </div>
      </div>`;
  }

  const linesHtml = buildEdgeSvgPaths(visibleNames);
  const selTbl = SCHEMA.tables.find((t) => t.name === SELECTED_TABLE);
  const drawerHtml = selTbl ? `
    <aside class="erd-drawer">
      <div class="drawer-box">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
          <strong style="font-size:14px;word-break:break-all;">${selTbl.name}</strong>
          <button class="btn" style="padding:2px 7px;font-size:11px;" onclick="SELECTED_TABLE=null;renderSidebar();renderMain()">✕</button>
        </div>
        <div style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap;">
          <span class="pill gold">${selTbl.domain}</span>
          <span class="pill pk">${selTbl.row_count} rows</span>
        </div>
        <div style="margin-top:8px;font-size:11.5px;color:var(--muted);">
          Primary Key: <strong style="color:var(--pk)">${selTbl.pk_columns.join(', ') || 'None (View)'}</strong>
        </div>
        <button class="btn active" style="width:100%;margin-top:10px;" onclick="selectTable('${selTbl.name}', true)">
          Open Full Schema &amp; Rows →
        </button>
      </div>

      <div class="drawer-box">
        <strong style="font-size:12px;color:var(--fk)">Outgoing FKs (${selTbl.outgoing_fks.length})</strong>
        ${selTbl.outgoing_fks.length ? selTbl.outgoing_fks.map((f) => `
          <button class="fk-chip" onclick="selectTable('${f.target_table}', false)">
            <span>${f.source_column} → <strong>${f.target_table}</strong></span>
            <span style="color:var(--muted);font-size:10.5px;">${f.target_column}</span>
          </button>`).join('') : '<div style="font-size:11.5px;color:var(--muted);margin-top:4px;">No parent FKs</div>'}
      </div>

      <div class="drawer-box">
        <strong style="font-size:12px;color:var(--gold)">Referenced By Children (${selTbl.incoming_fks.length})</strong>
        ${selTbl.incoming_fks.length ? selTbl.incoming_fks.map((f) => `
          <button class="fk-chip" onclick="selectTable('${f.source_table}', false)">
            <span><strong>${f.source_table}</strong>.${f.source_column}</span>
            <span style="color:var(--muted);font-size:10.5px;">${f.on_delete}</span>
          </button>`).join('') : '<div style="font-size:11.5px;color:var(--muted);margin-top:4px;">No child references</div>'}
      </div>
    </aside>` : '';

  host.innerHTML = `
    <div class="toolbar">
      <div class="chips">
        ${domains.map((d) => `<button class="btn ${DOMAIN_FILTER===d?'active':''}" onclick="setDomainFilter('${d}')">${d}</button>`).join('')}
      </div>
      <div class="chips">
        <button class="btn ${SHOW_ALL_EDGES?'active':''}" onclick="SHOW_ALL_EDGES=!SHOW_ALL_EDGES;renderMain()">
          ${SHOW_ALL_EDGES ? 'Showing All Links' : 'Focused Links'}
        </button>
        <button class="btn" onclick="ZOOM=Math.min(1.5,ZOOM+0.12);applyTransform()">＋</button>
        <span id="zoomPct" class="pill">${Math.round(ZOOM * 100)}%</span>
        <button class="btn" onclick="ZOOM=Math.max(0.3,ZOOM-0.12);applyTransform()">－</button>
        <button class="btn" onclick="computeLayout(getVisibleTables());renderMain();fitToScreen()">Fit View</button>
      </div>
    </div>
    <div class="erd-body ${selTbl ? '' : 'no-drawer'}">
      <div class="canvas-wrap" id="erdCanvasWrap" onmousedown="startPan(event)" onwheel="onWheelZoom(event)">
        <div class="world" id="erdWorld" style="width:${WORLD_BOUNDS.w}px;height:${WORLD_BOUNDS.h}px;transform:translate(${PAN.x}px,${PAN.y}px) scale(${ZOOM})">
          <svg class="erd-lines" id="erdSvg" width="${WORLD_BOUNDS.w}" height="${WORLD_BOUNDS.h}">${linesHtml}</svg>
          ${swimHtml}
          ${nodesHtml}
        </div>
      </div>
      ${drawerHtml}
    </div>`;
}

function renderAllLinks(host) {
  const rows = SCHEMA.edges.map((e) => `
    <tr>
      <td><button class="link-btn" onclick="selectTable('${e.source_table}', true)">${e.source_table}</button></td>
      <td style="font-family:monospace;color:var(--fk)">${e.source_column}</td>
      <td>→</td>
      <td><button class="link-btn" onclick="selectTable('${e.target_table}', true)">${e.target_table}</button></td>
      <td style="font-family:monospace;color:var(--pk)">${e.target_column}</td>
      <td><span class="pill">${e.on_delete}</span></td>
      <td style="color:var(--muted);font-family:monospace;font-size:11.5px;">${e.constraint_name}</td>
    </tr>`).join('');
  host.innerHTML = `<div class="panel-scroll">
    <div class="card">
      <h2 style="margin:0 0 6px;">All Foreign Key Connections (${SCHEMA.edges.length})</h2>
      <p style="margin:0;color:var(--muted);font-size:13px;">Every Foreign Key (FK) -> Primary Key (PK) relationship across Research Commons for XYZ University.</p>
    </div>
    <div class="card" style="padding:0;overflow:auto;">
      <table><thead><tr><th>Child Table</th><th>FK Column</th><th></th><th>Parent Table</th><th>PK / Target Column</th><th>On Delete</th><th>Constraint</th></tr></thead>
      <tbody>${rows}</tbody></table>
    </div></div>`;
}

function renderInspector(host) {
  const tbl = SCHEMA.tables.find((t) => t.name === SELECTED_TABLE);
  if (!tbl) {
    host.innerHTML = `<div class="panel-scroll"><div class="card">Select a table or view from the sidebar.</div></div>`;
    return;
  }
  let body = '';
  if (INSPECT_SUB === 'columns') {
    body = `<div class="card" style="padding:0;overflow:auto;"><table>
      <thead><tr><th>#</th><th>Column</th><th>Type</th><th>Key</th><th>Nullable</th><th>Default</th><th>FK Target</th></tr></thead>
      <tbody>${tbl.columns.map((c) => {
        const fk = c.fk_refs && c.fk_refs[0];
        return `<tr>
          <td>${c.ordinal}</td>
          <td style="font-family:monospace;font-weight:600">${c.name}</td>
          <td style="font-family:monospace;color:var(--gold)">${c.data_type}</td>
          <td>${c.is_pk?'<span class="pill pk">PK</span>':''} ${c.is_unique?'<span class="pill">UNIQUE</span>':''}</td>
          <td>${c.is_nullable?'NULL':'NOT NULL'}</td>
          <td style="font-family:monospace;font-size:11.5px;color:var(--muted)">${c.default || '—'}</td>
          <td>${fk ? `<button class="link-btn" onclick="selectTable('${fk.target_table}', true)">${fk.target_table}.${fk.target_column}</button> (${fk.on_delete})` : '—'}</td>
        </tr>`;
      }).join('')}</tbody></table></div>`;
  } else if (INSPECT_SUB === 'relations') {
    body = `<div class="card"><h3>Outgoing Foreign Keys (${tbl.outgoing_fks.length})</h3>
      ${tbl.outgoing_fks.length ? `<table><thead><tr><th>Column</th><th>References</th><th>On Delete</th><th>Constraint</th></tr></thead><tbody>
        ${tbl.outgoing_fks.map((f) => `<tr><td style="font-family:monospace;color:var(--fk)">${f.source_column}</td><td><button class="link-btn" onclick="selectTable('${f.target_table}', true)">${f.target_table}.${f.target_column}</button></td><td>${f.on_delete}</td><td style="font-family:monospace">${f.constraint_name}</td></tr>`).join('')}
      </tbody></table>` : '<p style="color:var(--muted)">None.</p>'}</div>
      <div class="card"><h3>Incoming References From Child Tables (${tbl.incoming_fks.length})</h3>
      ${tbl.incoming_fks.length ? `<table><thead><tr><th>Child Table</th><th>FK Column</th><th>Targets</th><th>On Delete</th></tr></thead><tbody>
        ${tbl.incoming_fks.map((f) => `<tr><td><button class="link-btn" onclick="selectTable('${f.source_table}', true)">${f.source_table}</button></td><td style="font-family:monospace;color:var(--fk)">${f.source_column}</td><td style="font-family:monospace;color:var(--pk)">${f.target_column}</td><td>${f.on_delete}</td></tr>`).join('')}
      </tbody></table>` : '<p style="color:var(--muted)">No child tables reference this relation.</p>'}</div>`;
  } else if (INSPECT_SUB === 'indexes') {
    body = `<div class="card"><h3>Indexes (${tbl.indexes.length})</h3>
      <table><thead><tr><th>Index Name</th><th>Method</th><th>Flags</th><th>Definition</th></tr></thead>
      <tbody>${tbl.indexes.map((ix) => `<tr><td style="font-family:monospace">${ix.index_name}</td><td><span class="pill gold">${ix.access_method}</span></td><td>${ix.is_primary?'PK ':''}${ix.is_unique?'UNIQUE':''}</td><td style="font-family:monospace;font-size:11.5px">${ix.definition}</td></tr>`).join('')}</tbody></table></div>
      ${tbl.view_definition ? `<div class="card"><h3>View SQL</h3><pre style="white-space:pre-wrap;font-size:12px;color:var(--gold)">${tbl.view_definition}</pre></div>` : ''}`;
  } else {
    const r = TABLE_ROWS;
    body = `<div class="card">
      <div style="display:flex;gap:8px;margin-bottom:10px;align-items:center;flex-wrap:wrap;">
        <input class="input" style="max-width:300px" placeholder="Search rows (Enter)..." value="${ROW_PAGE.search}" onkeydown="if(event.key==='Enter'){ROW_PAGE.search=this.value;ROW_PAGE.offset=0;loadTableRows('${tbl.name}')}" />
        <button class="btn" onclick="loadTableRows('${tbl.name}')">Refresh</button>
        <div style="margin-left:auto;display:flex;gap:6px;align-items:center;">
          <span class="pill">${r && r.total ? `${r.offset+1}-${Math.min(r.total, r.offset+r.rows.length)} of ${r.total}` : '0 rows'}</span>
          <button class="btn" ${!r || r.offset===0?'disabled':''} onclick="ROW_PAGE.offset=Math.max(0,ROW_PAGE.offset-ROW_PAGE.limit);loadTableRows('${tbl.name}')">‹ Prev</button>
          <button class="btn" ${!r || r.offset+r.limit>=r.total?'disabled':''} onclick="ROW_PAGE.offset+=ROW_PAGE.limit;loadTableRows('${tbl.name}')">Next ›</button>
        </div>
      </div>
      ${!r || !r.rows.length ? '<p style="color:var(--muted)">No rows in this table.</p>' : `<div style="overflow:auto;max-height:520px;"><table>
        <thead><tr>${r.columns.map((c) => `<th>${c}</th>`).join('')}</tr></thead>
        <tbody>${r.rows.map((row) => `<tr>${r.columns.map((c) => `<td style="max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${String(row[c]??'').replace(/"/g,'&quot;')}">${row[c]===null?'<span style="color:var(--muted)">NULL</span>':typeof row[c]==='object'?JSON.stringify(row[c]):String(row[c])}</td>`).join('')}</tr>`).join('')}</tbody>
      </table></div>`}
    </div>`;
  }

  host.innerHTML = `<div class="panel-scroll">
    <div class="card" style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
      <div>
        <h2 style="margin:0">${tbl.name} <span class="pill gold">${tbl.domain}</span> <span class="pill">${tbl.row_count} rows</span></h2>
        <div style="color:var(--muted);font-size:12.5px;margin-top:4px;">PK: ${tbl.pk_columns.join(', ') || 'None (View)'} · ${tbl.outgoing_fks.length} outgoing FKs · ${tbl.incoming_fks.length} incoming FKs · ${tbl.indexes.length} indexes</div>
      </div>
      <div class="chips">
        <button class="btn ${INSPECT_SUB==='columns'?'active':''}" onclick="INSPECT_SUB='columns';renderMain()">Columns &amp; Keys</button>
        <button class="btn ${INSPECT_SUB==='relations'?'active':''}" onclick="INSPECT_SUB='relations';renderMain()">FK Connections</button>
        <button class="btn ${INSPECT_SUB==='indexes'?'active':''}" onclick="INSPECT_SUB='indexes';renderMain()">Indexes</button>
        <button class="btn ${INSPECT_SUB==='rows'?'active':''}" onclick="INSPECT_SUB='rows';loadTableRows('${tbl.name}')">Browse Rows</button>
      </div>
    </div>
    ${body}
  </div>`;
}

function renderSqlConsole(host) {
  const presets = [
    ['Top Tables by Size & Rows', "SELECT relname AS table_name, n_live_tup AS approx_rows, pg_size_pretty(pg_total_relation_size(relid)) AS total_size FROM pg_stat_user_tables ORDER BY pg_total_relation_size(relid) DESC LIMIT 20"],
    ['Star Schema Fact Summary', "SELECT department, event_type, COUNT(*) AS events FROM fact_research_activity GROUP BY department, event_type ORDER BY events DESC LIMIT 25"],
    ['All Foreign Keys Map', "SELECT conrelid::regclass AS child_table, confrelid::regclass AS parent_table, pg_get_constraintdef(oid) AS fk_def FROM pg_constraint WHERE contype = 'f' ORDER BY 1, 2"],
  ];
  host.innerHTML = `<div class="panel-scroll">
    <div class="card">
      <div class="chips" style="margin-bottom:10px;">
        ${presets.map((p) => `<button class="btn" onclick="document.getElementById('sqlInput').value=decodeURIComponent('${encodeURIComponent(p[1])}')">${p[0]}</button>`).join('')}
      </div>
      <textarea class="sql-box" id="sqlInput">SELECT table_name, table_type FROM information_schema.tables WHERE table_schema = 'public' ORDER BY table_type, table_name;</textarea>
      <div style="margin-top:8px;display:flex;gap:10px;align-items:center;">
        <button class="btn active" onclick="executeSql()">Run Read-Only Query</button>
        <span style="font-size:12px;color:var(--muted)">Runs inside PostgreSQL SET TRANSACTION READ ONLY (sensitive password/token hashes automatically redacted).</span>
      </div>
    </div>
    <div id="sqlOutput"></div>
  </div>`;
}

async function executeSql() {
  const sql = document.getElementById('sqlInput').value;
  const out = document.getElementById('sqlOutput');
  out.innerHTML = '<div class="card">Executing query...</div>';
  const res = await fetch('/api/db/query', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({sql}) });
  const data = await res.json();
  if (!res.ok) {
    out.innerHTML = `<div class="card" style="border-color:var(--danger);color:var(--danger)">${data.detail || 'Query failed'}</div>`;
    return;
  }
  out.innerHTML = `<div class="card" style="overflow:auto;max-height:500px;">
    <div style="margin-bottom:8px;color:var(--muted);font-size:12px;">${data.row_count} rows returned</div>
    <table><thead><tr>${data.columns.map((c) => `<th>${c}</th>`).join('')}</tr></thead>
    <tbody>${data.rows.map((r) => `<tr>${data.columns.map((c) => `<td>${r[c]===null?'NULL':typeof r[c]==='object'?JSON.stringify(r[c]):String(r[c])}</td>`).join('')}</tr>`).join('')}</tbody></table>
  </div>`;
}

let dragState = null;
function startDragNode(ev, name) {
  if (!ev.target.closest('.node-head')) return;
  ev.stopPropagation();
  const p = POSITIONS[name];
  dragState = { type: 'node', name, startX: ev.clientX, startY: ev.clientY, origX: p.x, origY: p.y, el: ev.currentTarget };
}
function startPan(ev) {
  if (ev.target.closest('.node')) return;
  dragState = { type: 'pan', startX: ev.clientX, startY: ev.clientY, origX: PAN.x, origY: PAN.y };
}
function onWheelZoom(ev) {
  ev.preventDefault();
  ZOOM = Math.max(0.3, Math.min(1.5, Number((ZOOM - ev.deltaY * 0.0007).toFixed(2))));
  applyTransform();
}
window.addEventListener('mousemove', (ev) => {
  if (!dragState) return;
  const dx = ev.clientX - dragState.startX;
  const dy = ev.clientY - dragState.startY;
  if (dragState.type === 'node') {
    const p = POSITIONS[dragState.name];
    p.x = Math.round(dragState.origX + dx / ZOOM);
    p.y = Math.round(dragState.origY + dy / ZOOM);
    if (dragState.el) {
      dragState.el.style.left = p.x + 'px';
      dragState.el.style.top = p.y + 'px';
    }
    const svg = document.getElementById('erdSvg');
    if (svg) svg.innerHTML = buildEdgeSvgPaths(new Set(getVisibleTables().map((t) => t.name)));
  } else {
    PAN = { x: dragState.origX + dx, y: dragState.origY + dy };
    applyTransform();
  }
});
window.addEventListener('mouseup', () => { dragState = null; });

boot();
</script>
</body>
</html>"""


def create_db_explorer_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()
    api = FastAPI(title="Research Commons for XYZ University DB Explorer", docs_url=None, redoc_url=None)
    api.state.settings = cfg

    @api.get("/", response_class=HTMLResponse)
    def explorer_home() -> HTMLResponse:
        return HTMLResponse(_EXPLORER_HTML)

    @api.get("/health")
    def explorer_health() -> dict[str, str]:
        return {"status": "ok", "service": "db_explorer"}

    @api.get("/api/db/schema")
    def get_schema() -> dict[str, Any]:
        return introspect_database_schema(cfg.database_url)

    @api.get("/api/db/tables/{table_name}/rows")
    def get_table_rows_route(
        table_name: str,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        search: str | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            return fetch_table_rows(
                cfg.database_url,
                table_name=table_name,
                limit=limit,
                offset=offset,
                search=search,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/api/db/query")
    def post_readonly_query(body: SqlQueryRequest) -> dict[str, Any]:
        try:
            return run_readonly_query(cfg.database_url, sql=body.sql)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return api


app = create_db_explorer_app()
