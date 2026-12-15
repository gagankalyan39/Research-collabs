"""Unified 4-panel search across External Sources, Chanakya Library, Researchers & Posts (F5)."""

from __future__ import annotations

import asyncio
import logging
import math
import re
from typing import Any

from pgvector import Vector
from psycopg.types.json import Jsonb

from research_pipeline.mining.citation_graph import compute_and_store_pagerank
from research_pipeline.mining.dedup_and_entities import build_and_store_dedup_and_entities
from research_pipeline.mining.external_search import ExternalSearchService, deduplicate_and_merge_external
from research_pipeline.storage.postgres_store import _build_or_search_query

logger = logging.getLogger(__name__)


def _ensure_mining_indexes_ready(store: Any) -> None:
    """Ensure deduplication clusters and citation PageRank metrics are populated cleanly."""
    with store._connect(with_vector=False) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM dedup_clusters")
            has_dedup = int(cur.fetchone()["cnt"]) > 0
            cur.execute("SELECT COUNT(*) AS cnt FROM paper_graph_metrics")
            has_pr = int(cur.fetchone()["cnt"]) > 0
    if not has_dedup:
        build_and_store_dedup_and_entities(store)
    if not has_pr:
        compute_and_store_pagerank(store)


def backfill_search_embeddings(
    store: Any,
    embedder: Any,
    *,
    batch_size: int = 64,
    max_per_table: int = 2500,
) -> dict[str, int]:
    """Compute and persist 384-d BGE embeddings for external records, RSS articles & posts."""
    updated: dict[str, int] = {}
    targets = (
        ("external_catalog_records", "record_id", "title", "abstract"),
        ("rss_articles", "article_id", "title", "summary"),
        ("university_posts", "id", "title", "body"),
    )
    for table, pk_col, title_col, body_col in targets:
        with store._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT {pk_col} AS pk, {title_col} AS title, COALESCE({body_col}, '') AS body
                    FROM {table}
                    WHERE embedding IS NULL
                    LIMIT %s
                    """,
                    (max_per_table,),
                )
                rows = list(cur.fetchall())
        if not rows:
            updated[table] = 0
            continue

        count = 0
        for start in range(0, len(rows), batch_size):
            batch = rows[start : start + batch_size]
            texts = [f"{r['title']}\n{str(r['body'])[:900]}".strip() for r in batch]
            vecs = embedder.embed_passages(texts)
            with store._connect(with_vector=True) as conn:
                with conn.cursor() as cur:
                    cur.executemany(
                        f"UPDATE {table} SET embedding = %s WHERE {pk_col} = %s",
                        [(Vector(vec), r["pk"]) for r, vec in zip(batch, vecs, strict=True)],
                    )
                conn.commit()
            count += len(batch)
        updated[table] = count
    return updated


class UnifiedSearchService:
    """Single-query federated search combining keyword, FTS, pgvector semantic & PageRank ranking."""

    def __init__(self, store: Any, embedder: Any, settings: Any | None = None) -> None:
        self.store = store
        self.embedder = embedder
        self.settings = settings

    @staticmethod
    def _normalize_external_panel_item(item: dict[str, Any]) -> dict[str, Any]:
        merged = list(dict.fromkeys(item.get("merged_sources") or item.get("sources") or [item.get("source") or "external"]))
        out = dict(item)
        out["sources"] = merged
        out["merged_sources"] = merged
        out["merged_count"] = len(merged)
        out["duplicate_count"] = len(merged)
        out.setdefault("url", out.get("source_url"))
        out.setdefault("pagerank", 0.0)
        out.setdefault("citation_count", 0)
        return out

    def search(
        self,
        *,
        query: str,
        user_id: str | None = None,
        mode: str = "hybrid",
        department: str | None = None,
        source: str | None = None,
        content_type: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        limit: int = 12,
        offset: int = 0,
        record_history: bool = True,
        include_live_external: bool = True,
    ) -> dict[str, Any]:
        """Run unified search returning all 4 deduplicated & ranked panels in one response."""
        _ensure_mining_indexes_ready(self.store)

        clean_q = " ".join((query or "").split()).strip()
        clean_mode = mode if mode in {"hybrid", "keyword", "semantic"} else "hybrid"
        clean_dept = department.strip().upper() if department and department.strip() else None
        clean_src = source.strip().lower() if source and source.strip() else None
        clean_type = content_type.strip().lower() if content_type and content_type.strip() else None

        year_from = int(date_from[:4]) if date_from and re.match(r"^\d{4}", date_from) else None
        year_to = int(date_to[:4]) if date_to and re.match(r"^\d{4}", date_to) else None

        query_vec = None
        if clean_q and clean_mode in {"hybrid", "semantic"}:
            query_vec = Vector(self.embedder.embed_query(clean_q))
        or_terms = _build_or_search_query(clean_q) if clean_q else None

        want_panel = {
            "external": clean_type in (None, "", "all", "external", "paper", "article"),
            "library": clean_type in (None, "", "all", "library", "paper"),
            "researchers": clean_type in (None, "", "all", "researchers", "researcher"),
            "posts": clean_type in (None, "", "all", "posts", "post", "discussion"),
        }

        if want_panel["external"]:
            local_external_res = self._search_external(
                clean_q=clean_q,
                or_terms=or_terms,
                query_vec=query_vec,
                mode=clean_mode,
                department=clean_dept,
                source=clean_src,
                year_from=year_from,
                year_to=year_to,
                limit=offset + limit,
                offset=0,
            )
            local_items = [self._normalize_external_panel_item(it) for it in (local_external_res.get("items") or [])]
            ext_warnings: list[str] = []
            provider_status: dict[str, Any] = {}
            live_items: list[dict[str, Any]] = []
            if clean_q and include_live_external and self.settings is not None:
                try:
                    ext_svc = ExternalSearchService(self.store, self.settings)
                    live_res = asyncio.run(
                        ext_svc.search(
                            query=clean_q,
                            source=clean_src,
                            year_from=year_from,
                            year_to=year_to,
                            date_from=date_from,
                            date_to=date_to,
                            department=clean_dept,
                            limit=max(limit + offset, 20),
                            offset=0,
                            include_live=True,
                        )
                    )
                    live_items = [self._normalize_external_panel_item(it) for it in (live_res.get("items") or [])]
                    provider_status = dict(live_res.get("provider_status") or {})
                    ext_warnings = list(live_res.get("warnings") or [])
                except Exception as exc:
                    ext_warnings.append(f"Live external scholarly providers unavailable: {exc}")

            if live_items:
                combined_raw = [*local_items, *live_items]
                merged_ext, extra_dups = deduplicate_and_merge_external(combined_raw)
                for it in merged_ext:
                    it["relevance_score"] = max(float(it.get("relevance_score") or 0.0), 0.35)
                merged_ext.sort(
                    key=lambda x: (-float(x.get("relevance_score") or 0.0), -int(x.get("citation_count") or 0), x.get("title") or "")
                )
                external_res = {
                    "total": max(int(local_external_res.get("total") or 0), len(merged_ext)),
                    "merged_duplicates_hidden": int(local_external_res.get("merged_duplicates_hidden") or 0) + extra_dups,
                    "provider_status": provider_status,
                    "warnings": ext_warnings,
                    "items": merged_ext[offset : offset + limit],
                }
            else:
                external_res = {
                    "total": int(local_external_res.get("total") or 0),
                    "merged_duplicates_hidden": int(local_external_res.get("merged_duplicates_hidden") or 0),
                    "provider_status": provider_status,
                    "warnings": ext_warnings,
                    "items": local_items[offset : offset + limit],
                }
        else:
            external_res = {"total": 0, "merged_duplicates_hidden": 0, "items": []}

        library_res = (
            self._search_library(
                clean_q=clean_q,
                or_terms=or_terms,
                query_vec=query_vec,
                mode=clean_mode,
                user_id=user_id,
                department=clean_dept,
                source=clean_src,
                year_from=year_from,
                year_to=year_to,
                limit=limit,
                offset=offset,
            )
            if want_panel["library"]
            else {"total": 0, "items": []}
        )

        researchers_res = (
            self._search_researchers(
                clean_q=clean_q,
                user_id=user_id,
                department=clean_dept,
                limit=limit,
                offset=offset,
            )
            if want_panel["researchers"]
            else {"total": 0, "items": []}
        )

        posts_res = (
            self._search_posts(
                clean_q=clean_q,
                or_terms=or_terms,
                query_vec=query_vec,
                mode=clean_mode,
                user_id=user_id,
                department=clean_dept,
                date_from=date_from,
                date_to=date_to,
                limit=limit,
                offset=offset,
            )
            if want_panel["posts"]
            else {"total": 0, "items": []}
        )

        counts = {
            "external": external_res["total"],
            "library": library_res["total"],
            "researchers": researchers_res["total"],
            "posts": posts_res["total"],
        }

        if record_history and user_id and clean_q:
            try:
                with self.store._connect(with_vector=False) as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO user_search_history (user_id, query, filters, result_counts)
                            VALUES (%s, %s, %s, %s)
                            """,
                            (
                                user_id,
                                clean_q,
                                Jsonb(
                                    {
                                        "mode": clean_mode,
                                        "department": clean_dept,
                                        "source": clean_src,
                                        "content_type": clean_type,
                                        "date_from": date_from,
                                        "date_to": date_to,
                                    }
                                ),
                                Jsonb(counts),
                            ),
                        )
                    conn.commit()
            except Exception as exc:
                logger.warning("Failed logging search history: %s", exc)

        return {
            "query": clean_q,
            "mode": clean_mode,
            "filters": {
                "department": clean_dept,
                "source": clean_src,
                "content_type": clean_type,
                "date_from": date_from,
                "date_to": date_to,
            },
            "panels": {
                "external": external_res,
                "library": library_res,
                "researchers": researchers_res,
                "posts": posts_res,
            },
            "totals": counts,
        }

    def _search_external(
        self,
        *,
        clean_q: str,
        or_terms: str | None,
        query_vec: Vector | None,
        mode: str,
        department: str | None,
        source: str | None,
        year_from: int | None,
        year_to: int | None,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        """Search external_catalog_records + rss_articles, deduplicating merged records via cluster_id."""
        with self.store._connect(with_vector=True) as conn:
            with conn.cursor() as cur:
                where_ext = ["1=1"]
                params: dict[str, Any] = {
                    "cand_limit": max(80, (offset + limit) * 6),
                    "like_q": f"%{clean_q.lower()}%",
                    "or_terms": or_terms or clean_q or "research",
                    "query_vec": query_vec,
                }
                if department:
                    where_ext.append("UPPER(COALESCE(e.department, '')) = %(dept)s")
                    params["dept"] = department
                if source and source != "rss":
                    where_ext.append("LOWER(e.source) = %(src)s")
                    params["src"] = source
                elif source == "rss":
                    where_ext.append("1=0")
                if year_from is not None:
                    where_ext.append("(e.published_year IS NULL OR e.published_year >= %(yfrom)s)")
                    params["yfrom"] = year_from
                if year_to is not None:
                    where_ext.append("(e.published_year IS NULL OR e.published_year <= %(yto)s)")
                    params["yto"] = year_to

                if clean_q:
                    if mode == "keyword":
                        where_ext.append(
                            "(LOWER(e.title) LIKE %(like_q)s OR LOWER(COALESCE(e.abstract, '')) LIKE %(like_q)s "
                            "OR LOWER(e.authors::text) LIKE %(like_q)s "
                            "OR to_tsvector('english', COALESCE(e.title, '') || ' ' || COALESCE(e.abstract, '')) @@ websearch_to_tsquery('english', %(or_terms)s))"
                        )
                    elif mode == "semantic":
                        where_ext.append("e.embedding IS NOT NULL")
                    else:
                        where_ext.append(
                            "(LOWER(e.title) LIKE %(like_q)s OR LOWER(COALESCE(e.abstract, '')) LIKE %(like_q)s "
                            "OR LOWER(e.authors::text) LIKE %(like_q)s "
                            "OR to_tsvector('english', COALESCE(e.title, '') || ' ' || COALESCE(e.abstract, '')) @@ websearch_to_tsquery('english', %(or_terms)s) "
                            "OR e.embedding IS NOT NULL)"
                        )

                kw_expr = (
                    "ts_rank_cd(to_tsvector('english', COALESCE(e.title, '') || ' ' || COALESCE(e.abstract, '')), "
                    "websearch_to_tsquery('english', %(or_terms)s)) "
                    "+ CASE WHEN LOWER(e.title) LIKE %(like_q)s THEN 0.5 ELSE 0.0 END"
                    if clean_q
                    else "0.0"
                )
                sem_expr = (
                    "CASE WHEN e.embedding IS NOT NULL THEN GREATEST(0.0, 1.0 - (e.embedding <=> %(query_vec)s)) ELSE 0.0 END"
                    if (clean_q and query_vec is not None and mode in {"hybrid", "semantic"})
                    else "0.0"
                )

                cur.execute(
                    f"""
                    SELECT
                        e.record_id,
                        e.source,
                        e.canonical_uid,
                        e.title,
                        e.authors,
                        e.abstract,
                        e.doi,
                        e.arxiv_id,
                        e.openalex_id,
                        e.department,
                        e.published_year,
                        dc.cluster_id,
                        dc.canonical_title,
                        dc.canonical_doi,
                        dc.canonical_arxiv_id,
                        dc.canonical_openalex_id,
                        dc.canonical_paper_id,
                        dc.sources AS merged_sources,
                        dc.match_reasons,
                        COALESCE(pgm.pagerank, pgm2.pagerank, 0.0) AS pagerank,
                        COALESCE(pgm.in_degree, pgm2.in_degree, 0) AS citation_count,
                        ({kw_expr}) AS kw_score,
                        ({sem_expr}) AS sem_score
                    FROM external_catalog_records e
                    LEFT JOIN dedup_record_links drl ON drl.record_id = e.record_id
                    LEFT JOIN dedup_clusters dc ON dc.cluster_id = drl.cluster_id
                    LEFT JOIN paper_graph_metrics pgm ON pgm.openalex_id = COALESCE(dc.canonical_openalex_id, e.openalex_id)
                    LEFT JOIN paper_graph_metrics pgm2 ON pgm2.paper_id = dc.canonical_paper_id
                    WHERE {' AND '.join(where_ext)}
                    ORDER BY
                        (0.45 * LEAST(1.0, ({kw_expr})) + 0.55 * ({sem_expr}) + 0.12 * COALESCE(pgm.pagerank, pgm2.pagerank, 0.0)) DESC,
                        e.published_year DESC NULLS LAST,
                        e.record_id ASC
                    LIMIT %(cand_limit)s
                    """,
                    params,
                )
                ext_candidates = list(cur.fetchall())

                # Also query RSS articles when not filtered solely to scholarly non-RSS sources
                rss_candidates: list[dict[str, Any]] = []
                if source in (None, "", "rss"):
                    where_rss = ["1=1"]
                    if department:
                        where_rss.append("UPPER(COALESCE(r.department, '')) = %(dept)s")
                    if clean_q:
                        if mode == "keyword":
                            where_rss.append(
                                "(LOWER(r.title) LIKE %(like_q)s OR LOWER(COALESCE(r.summary, '')) LIKE %(like_q)s "
                                "OR to_tsvector('english', COALESCE(r.title, '') || ' ' || COALESCE(r.summary, '')) @@ websearch_to_tsquery('english', %(or_terms)s))"
                            )
                        elif mode == "semantic":
                            where_rss.append("r.embedding IS NOT NULL")
                        else:
                            where_rss.append(
                                "(LOWER(r.title) LIKE %(like_q)s OR LOWER(COALESCE(r.summary, '')) LIKE %(like_q)s "
                                "OR to_tsvector('english', COALESCE(r.title, '') || ' ' || COALESCE(r.summary, '')) @@ websearch_to_tsquery('english', %(or_terms)s) "
                                "OR r.embedding IS NOT NULL)"
                            )
                    r_kw = (
                        "ts_rank_cd(to_tsvector('english', COALESCE(r.title, '') || ' ' || COALESCE(r.summary, '')), "
                        "websearch_to_tsquery('english', %(or_terms)s)) "
                        "+ CASE WHEN LOWER(r.title) LIKE %(like_q)s THEN 0.45 ELSE 0.0 END"
                        if clean_q
                        else "0.0"
                    )
                    r_sem = (
                        "CASE WHEN r.embedding IS NOT NULL THEN GREATEST(0.0, 1.0 - (r.embedding <=> %(query_vec)s)) ELSE 0.0 END"
                        if (clean_q and query_vec is not None and mode in {"hybrid", "semantic"})
                        else "0.0"
                    )
                    cur.execute(
                        f"""
                        SELECT
                            r.article_id AS record_id,
                            'rss' AS source,
                            r.feed_name,
                            r.category,
                            r.title,
                            r.summary AS abstract,
                            r.url AS source_url,
                            r.department,
                            r.published_at,
                            r.tags,
                            ({r_kw}) AS kw_score,
                            ({r_sem}) AS sem_score
                        FROM rss_articles r
                        WHERE {' AND '.join(where_rss)}
                        ORDER BY (0.5 * LEAST(1.0, ({r_kw})) + 0.5 * ({r_sem})) DESC, r.article_id ASC
                        LIMIT %(cand_limit)s
                        """,
                        params,
                    )
                    rss_candidates = list(cur.fetchall())

        # Deduplicate across clusters so each unique work appears ONCE with all merged sources!
        merged_by_cluster: dict[str, dict[str, Any]] = {}
        dup_hidden = 0
        for r in ext_candidates:
            kw_s = min(1.0, float(r.get("kw_score") or 0.0))
            sem_s = float(r.get("sem_score") or 0.0)
            pr = float(r.get("pagerank") or 0.0)
            if clean_q:
                if mode == "keyword":
                    rel = 0.92 * kw_s + 0.08 * pr
                elif mode == "semantic":
                    rel = 0.88 * sem_s + 0.12 * pr
                else:
                    rel = 0.42 * kw_s + 0.46 * sem_s + 0.12 * pr
            else:
                rel = 0.6 * pr + 0.4 * ((int(r.get("published_year") or 2020) - 2010) / 20.0)

            # Filter out weak noise when embedding query didn't match closely in semantic-only mode
            if clean_q and mode == "semantic" and sem_s < 0.35 and kw_s == 0:
                continue

            cid = str(r.get("cluster_id") or r["record_id"])
            sources = list(r.get("merged_sources") or [r["source"]])
            if r["source"] not in sources:
                sources.append(r["source"])

            item = {
                "record_id": r["record_id"],
                "cluster_id": cid,
                "item_type": "paper",
                "title": r.get("canonical_title") or r["title"],
                "authors": list(r.get("authors") or []),
                "abstract": r.get("abstract") or "",
                "source": r["source"],
                "sources": sources,
                "merged_count": len(sources),
                "match_reasons": list(r.get("match_reasons") or ["singleton"]),
                "doi": r.get("canonical_doi") or r.get("doi"),
                "arxiv_id": r.get("canonical_arxiv_id") or r.get("arxiv_id"),
                "openalex_id": r.get("canonical_openalex_id") or r.get("openalex_id"),
                "library_paper_id": r.get("canonical_paper_id"),
                "department": r.get("department"),
                "published_year": r.get("published_year"),
                "pagerank": round(pr, 4),
                "citation_count": int(r.get("citation_count") or 0),
                "relevance_score": round(rel, 4),
            }
            if cid in merged_by_cluster:
                dup_hidden += 1
                prev = merged_by_cluster[cid]
                if item["relevance_score"] > prev["relevance_score"]:
                    merged_by_cluster[cid] = item
            else:
                merged_by_cluster[cid] = item

        for r in rss_candidates:
            kw_s = min(1.0, float(r.get("kw_score") or 0.0))
            sem_s = float(r.get("sem_score") or 0.0)
            if clean_q and mode == "semantic" and sem_s < 0.38 and kw_s == 0:
                continue
            rel = (0.95 * kw_s if mode == "keyword" else (0.95 * sem_s if mode == "semantic" else 0.48 * kw_s + 0.52 * sem_s)) * 0.92
            cid = f"rss_{r['record_id']}"
            merged_by_cluster[cid] = {
                "record_id": r["record_id"],
                "cluster_id": cid,
                "item_type": "article",
                "title": r["title"],
                "authors": [r.get("feed_name") or "RSS Feed"],
                "abstract": r.get("abstract") or "",
                "source": "rss",
                "sources": [f"rss:{r.get('feed_name') or 'feed'}"],
                "merged_count": 1,
                "match_reasons": ["rss_feed"],
                "source_url": r.get("source_url"),
                "department": r.get("department"),
                "published_at": r.get("published_at"),
                "tags": list(r.get("tags") or []),
                "pagerank": 0.0,
                "citation_count": 0,
                "relevance_score": round(rel, 4),
            }

        ordered = sorted(merged_by_cluster.values(), key=lambda x: (-x["relevance_score"], -x["pagerank"], x["title"]))
        return {
            "total": len(ordered),
            "merged_duplicates_hidden": dup_hidden,
            "items": ordered[offset : offset + limit],
        }

    def _search_library(
        self,
        *,
        clean_q: str,
        or_terms: str | None,
        query_vec: Vector | None,
        mode: str,
        user_id: str | None,
        department: str | None,
        source: str | None,
        year_from: int | None,
        year_to: int | None,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        """Search Chanakya Library PDFs + university_library_items with strict ACL & PageRank."""
        acl_cond = (
            "(p.visibility = 'public' "
            "OR (CAST(%(uid)s AS TEXT) IS NOT NULL AND p.owner_user_id = CAST(%(uid)s AS TEXT)) "
            "OR (CAST(%(uid)s AS TEXT) IS NOT NULL AND EXISTS ("
            "SELECT 1 FROM document_access da WHERE da.paper_id = p.id AND da.user_id = CAST(%(uid)s AS TEXT))))"
        )
        where_parts = [acl_cond]
        params: dict[str, Any] = {
            "uid": user_id,
            "like_q": f"%{clean_q.lower()}%",
            "or_terms": or_terms or clean_q or "research",
            "query_vec": query_vec,
            "cand_limit": max(80, (offset + limit) * 4),
        }
        if department:
            where_parts.append("UPPER(p.pdf_path) LIKE %(dept_path)s")
            params["dept_path"] = f"%/library/{department}/%"
        if source and source != "rss":
            where_parts.append("LOWER(p.source) = %(src)s")
            params["src"] = source
        if year_from is not None:
            where_parts.append("(p.published_year IS NULL OR p.published_year >= %(yfrom)s)")
            params["yfrom"] = year_from
        if year_to is not None:
            where_parts.append("(p.published_year IS NULL OR p.published_year <= %(yto)s)")
            params["yto"] = year_to

        with self.store._connect(with_vector=True) as conn:
            with conn.cursor() as cur:
                # 1. Semantic best-passage match per accessible paper using pgvector HNSW
                vec_scores_by_paper: dict[int, float] = {}
                snippet_by_paper: dict[int, str] = {}
                if clean_q and query_vec is not None and mode in {"hybrid", "semantic"}:
                    cur.execute(
                        f"""
                        WITH top_passages AS (
                            SELECT
                                ps.paper_id,
                                ps.text,
                                1.0 - (ps.embedding <=> %(query_vec)s) AS sim
                            FROM passages ps
                            INNER JOIN papers p ON p.id = ps.paper_id
                            WHERE { ' AND '.join(where_parts) }
                            ORDER BY ps.embedding <=> %(query_vec)s
                            LIMIT 120
                        )
                        SELECT DISTINCT ON (paper_id) paper_id, text, sim
                        FROM top_passages
                        ORDER BY paper_id, sim DESC
                        """,
                        params,
                    )
                    for row in cur.fetchall():
                        pid = int(row["paper_id"])
                        vec_scores_by_paper[pid] = max(0.0, float(row["sim"]))
                        snippet_by_paper[pid] = str(row["text"])[:220]

                # 2. Keyword + FTS match on paper title/abstract/authors + library save count + PageRank + dedup sources
                if clean_q and mode == "keyword":
                    where_parts.append(
                        "(LOWER(p.title) LIKE %(like_q)s OR LOWER(COALESCE(p.abstract, '')) LIKE %(like_q)s "
                        "OR LOWER(p.authors::text) LIKE %(like_q)s "
                        "OR to_tsvector('english', p.title) @@ websearch_to_tsquery('english', %(or_terms)s))"
                    )
                elif clean_q and mode == "semantic" and vec_scores_by_paper:
                    where_parts.append("p.id = ANY(%(vec_pids)s)")
                    params["vec_pids"] = list(vec_scores_by_paper.keys())
                elif clean_q and vec_scores_by_paper:
                    where_parts.append(
                        "(p.id = ANY(%(vec_pids)s) OR LOWER(p.title) LIKE %(like_q)s "
                        "OR LOWER(COALESCE(p.abstract, '')) LIKE %(like_q)s "
                        "OR to_tsvector('english', p.title) @@ websearch_to_tsquery('english', %(or_terms)s))"
                    )
                    params["vec_pids"] = list(vec_scores_by_paper.keys())
                elif clean_q:
                    where_parts.append(
                        "(LOWER(p.title) LIKE %(like_q)s OR LOWER(COALESCE(p.abstract, '')) LIKE %(like_q)s "
                        "OR LOWER(p.authors::text) LIKE %(like_q)s)"
                    )

                kw_expr = (
                    "ts_rank_cd(to_tsvector('english', p.title || ' ' || COALESCE(p.abstract, '')), "
                    "websearch_to_tsquery('english', %(or_terms)s)) "
                    "+ CASE WHEN LOWER(p.title) LIKE %(like_q)s THEN 0.55 ELSE 0.0 END"
                    if clean_q
                    else "0.0"
                )
                cur.execute(
                    f"""
                    SELECT
                        p.id, p.title, p.authors, p.abstract, p.source, p.doi, p.arxiv_id, p.openalex_id,
                        p.published_year, p.page_count, p.visibility, p.source_url, p.pdf_path,
                        COALESCE(pgm.pagerank, 0.0) AS pagerank,
                        COALESCE(pgm.in_degree, 0) AS citation_count,
                        COALESCE(dc.sources, '[]'::jsonb) AS merged_sources,
                        (
                            (SELECT COUNT(*) FROM library_saves ls WHERE ls.paper_id = p.id)
                            + (SELECT COUNT(*) FROM user_saved_items usi INNER JOIN university_library_items uli ON uli.id = usi.library_item_id WHERE uli.paper_id = p.id)
                        ) AS save_count,
                        ({kw_expr}) AS kw_score
                    FROM papers p
                    LEFT JOIN paper_graph_metrics pgm ON pgm.paper_id = p.id
                    LEFT JOIN dedup_record_links drl ON drl.record_id = 'lib_paper_' || p.id::text
                    LEFT JOIN dedup_clusters dc ON dc.cluster_id = drl.cluster_id
                    WHERE { ' AND '.join(where_parts) }
                    LIMIT %(cand_limit)s
                    """,
                    params,
                )
                rows = list(cur.fetchall())

        items: list[dict[str, Any]] = []
        for r in rows:
            pid = int(r["id"])
            kw_s = min(1.0, float(r.get("kw_score") or 0.0))
            sem_s = vec_scores_by_paper.get(pid, 0.0)
            pr = float(r.get("pagerank") or 0.0)
            save_cnt = int(r.get("save_count") or 0)
            pop = min(1.0, math.log1p(save_cnt) / 4.0)
            if clean_q:
                if mode == "keyword":
                    rel = 0.85 * kw_s + 0.09 * pr + 0.06 * pop
                elif mode == "semantic":
                    rel = 0.82 * sem_s + 0.12 * pr + 0.06 * pop
                else:
                    rel = 0.36 * kw_s + 0.46 * sem_s + 0.12 * pr + 0.06 * pop
            else:
                rel = 0.55 * pr + 0.45 * pop

            sources = list(r.get("merged_sources") or [])
            if not sources:
                sources = [str(r.get("source") or "university_library")]
            items.append(
                {
                    "paper_id": pid,
                    "title": r["title"],
                    "authors": list(r.get("authors") or []),
                    "abstract": r.get("abstract") or "",
                    "matched_snippet": snippet_by_paper.get(pid),
                    "source": r["source"],
                    "sources": sources,
                    "doi": r.get("doi"),
                    "arxiv_id": r.get("arxiv_id"),
                    "openalex_id": r.get("openalex_id"),
                    "published_year": r.get("published_year"),
                    "page_count": int(r.get("page_count") or 0),
                    "visibility": r.get("visibility") or "public",
                    "save_count": save_cnt,
                    "pagerank": round(pr, 4),
                    "citation_count": int(r.get("citation_count") or 0),
                    "relevance_score": round(rel, 4),
                }
            )

        items.sort(key=lambda x: (-x["relevance_score"], -x["save_count"], -x["pagerank"], x["paper_id"]))
        return {"total": len(items), "items": items[offset : offset + limit]}

    def _search_researchers(
        self,
        *,
        clean_q: str,
        user_id: str | None,
        department: str | None,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        """Search university_members by name, department, research interests, and bio."""
        where = ["LOWER(m.email) NOT LIKE 'promo.acct%%'"]
        params: dict[str, Any] = {
            "like_q": f"%{clean_q.lower()}%",
            "limit": limit,
            "offset": offset,
        }
        if department:
            where.append("UPPER(m.department) = %(dept)s")
            params["dept"] = department
        if clean_q:
            tokens = [t for t in re.findall(r"[A-Za-z0-9]{2,}", clean_q.lower())][:6]
            token_clauses = []
            for idx, tok in enumerate(tokens):
                k = f"tok_{idx}"
                params[k] = f"%{tok}%"
                token_clauses.append(
                    f"(LOWER(m.name) LIKE %({k})s OR LOWER(COALESCE(m.bio, '')) LIKE %({k})s "
                    f"OR LOWER(m.interests::text) LIKE %({k})s OR LOWER(m.department) LIKE %({k})s)"
                )
            if token_clauses:
                where.append("(" + " OR ".join(token_clauses) + ")")

        with self.store._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                following_ids: set[int] = set()
                viewer_mid: int | None = None
                if user_id:
                    cur.execute("SELECT id FROM university_members WHERE user_id = %s LIMIT 1", (user_id,))
                    vm = cur.fetchone()
                    if vm:
                        viewer_mid = int(vm["id"])
                        cur.execute("SELECT followee_id FROM member_follows WHERE follower_id = %s", (viewer_mid,))
                        following_ids = {int(r["followee_id"]) for r in cur.fetchall()}

                cur.execute(
                    f"""
                    SELECT
                        m.id, m.member_key, m.user_id, m.name, m.email, m.role, m.department,
                        m.interests, m.bio, m.homepage_url, m.publications_url,
                        (SELECT COUNT(*) FROM member_follows mf WHERE mf.followee_id = m.id) AS followers_count,
                        (SELECT COUNT(*) FROM university_posts up WHERE up.author_id = m.id AND up.is_deleted = FALSE) AS posts_count,
                        (SELECT COUNT(*) FROM library_saves ls WHERE ls.member_id = m.id) AS saves_count
                    FROM university_members m
                    WHERE { ' AND '.join(where) }
                    ORDER BY
                        CASE WHEN %(like_q)s <> '%%' AND LOWER(m.name) LIKE %(like_q)s THEN 0 ELSE 1 END,
                        followers_count DESC, m.id ASC
                    """,
                    params,
                )
                rows = list(cur.fetchall())

        q_tokens = set(re.findall(r"[A-Za-z0-9]{2,}", clean_q.lower())) if clean_q else set()
        scored: list[dict[str, Any]] = []
        for r in rows:
            blob = f"{r['name']} {r['department']} {r.get('bio') or ''} {' '.join(str(x) for x in (r.get('interests') or []))}".lower()
            hits = sum(1 for tok in q_tokens if tok in blob) if q_tokens else 0
            exact_name = 1.0 if clean_q and clean_q.lower() in r["name"].lower() else 0.0
            rel = (
                (0.55 * exact_name + 0.35 * (hits / max(1, len(q_tokens))) + 0.10 * min(1.0, math.log1p(int(r["followers_count"])) / 4.0))
                if q_tokens
                else min(1.0, math.log1p(int(r["followers_count"])) / 4.0)
            )
            mid = int(r["id"])
            scored.append(
                {
                    **dict(r),
                    "is_following": mid in following_ids,
                    "is_self": viewer_mid is not None and mid == viewer_mid,
                    "relevance_score": round(rel, 4),
                }
            )
        scored.sort(key=lambda x: (-x["relevance_score"], -int(x["followers_count"]), x["id"]))
        return {"total": len(scored), "items": scored[offset : offset + limit]}

    def _search_posts(
        self,
        *,
        clean_q: str,
        or_terms: str | None,
        query_vec: Vector | None,
        mode: str,
        user_id: str | None,
        department: str | None,
        date_from: str | None,
        date_to: str | None,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        """Search university_posts + comment previews using FTS, keyword & pgvector semantic ranking."""
        where = ["p.is_deleted = FALSE", "LOWER(m.email) NOT LIKE 'promo.acct%%'"]
        params: dict[str, Any] = {
            "like_q": f"%{clean_q.lower()}%",
            "or_terms": or_terms or clean_q or "research",
            "query_vec": query_vec,
            "cand_limit": max(80, (offset + limit) * 4),
        }
        if department:
            where.append("UPPER(p.department) = %(dept)s")
            params["dept"] = department
        if date_from:
            where.append("p.created_at >= CAST(%(dfrom)s AS TIMESTAMPTZ)")
            params["dfrom"] = date_from
        if date_to:
            where.append("p.created_at <= CAST(%(dto)s AS TIMESTAMPTZ)")
            params["dto"] = date_to

        if clean_q:
            if mode == "keyword":
                where.append(
                    "(LOWER(p.title) LIKE %(like_q)s OR LOWER(p.body) LIKE %(like_q)s "
                    "OR LOWER(p.tags::text) LIKE %(like_q)s "
                    "OR to_tsvector('english', p.title || ' ' || p.body) @@ websearch_to_tsquery('english', %(or_terms)s) "
                    "OR EXISTS (SELECT 1 FROM university_comments uc WHERE uc.post_id = p.id AND LOWER(uc.body) LIKE %(like_q)s))"
                )
            elif mode == "semantic":
                where.append("p.embedding IS NOT NULL")
            else:
                where.append(
                    "(LOWER(p.title) LIKE %(like_q)s OR LOWER(p.body) LIKE %(like_q)s "
                    "OR LOWER(p.tags::text) LIKE %(like_q)s "
                    "OR to_tsvector('english', p.title || ' ' || p.body) @@ websearch_to_tsquery('english', %(or_terms)s) "
                    "OR p.embedding IS NOT NULL)"
                )

        kw_expr = (
            "ts_rank_cd(to_tsvector('english', p.title || ' ' || p.body), websearch_to_tsquery('english', %(or_terms)s)) "
            "+ CASE WHEN LOWER(p.title) LIKE %(like_q)s THEN 0.5 ELSE 0.0 END"
            if clean_q
            else "0.0"
        )
        sem_expr = (
            "CASE WHEN p.embedding IS NOT NULL THEN GREATEST(0.0, 1.0 - (p.embedding <=> %(query_vec)s)) ELSE 0.0 END"
            if (clean_q and query_vec is not None and mode in {"hybrid", "semantic"})
            else "0.0"
        )

        with self.store._connect(with_vector=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT
                        p.id, p.author_id, p.department, p.title, p.body, p.tags,
                        p.paper_id, p.link_url, p.upvotes, p.share_count, p.created_at,
                        m.name AS author_name, m.role AS author_role,
                        pa.title AS paper_title, pa.visibility AS paper_visibility, pa.owner_user_id AS paper_owner_user_id,
                        (SELECT COUNT(*) FROM university_comments c WHERE c.post_id = p.id) AS comment_count,
                        ({kw_expr}) AS kw_score,
                        ({sem_expr}) AS sem_score
                    FROM university_posts p
                    INNER JOIN university_members m ON m.id = p.author_id
                    LEFT JOIN papers pa ON pa.id = p.paper_id
                    WHERE { ' AND '.join(where) }
                    ORDER BY (0.5 * LEAST(1.0, ({kw_expr})) + 0.5 * ({sem_expr})) DESC, p.upvotes DESC, p.created_at DESC
                    LIMIT %(cand_limit)s
                    """,
                    params,
                )
                rows = list(cur.fetchall())

        items: list[dict[str, Any]] = []
        for r in rows:
            kw_s = min(1.0, float(r.get("kw_score") or 0.0))
            sem_s = float(r.get("sem_score") or 0.0)
            if clean_q and mode == "semantic" and sem_s < 0.36 and kw_s == 0:
                continue
            pop = min(1.0, math.log1p(int(r.get("upvotes") or 0) + int(r.get("comment_count") or 0)) / 5.0)
            rel = (
                0.85 * kw_s + 0.15 * pop
                if mode == "keyword"
                else (0.85 * sem_s + 0.15 * pop if mode == "semantic" else 0.40 * kw_s + 0.45 * sem_s + 0.15 * pop)
            )
            item = dict(r)
            if item.get("paper_id") and item.get("paper_visibility") != "public":
                if not user_id or item.get("paper_owner_user_id") != user_id:
                    if not user_id or not self.store.user_can_access_document(int(item["paper_id"]), user_id):
                        item["paper_id"] = None
                        item["paper_title"] = None
            item["relevance_score"] = round(rel, 4)
            items.append(item)

        items.sort(key=lambda x: (-x["relevance_score"], -int(x["upvotes"]), -x["id"]))
        return {"total": len(items), "items": items[offset : offset + limit]}

    def get_search_history(self, user_id: str, limit: int = 12) -> list[dict[str, Any]]:
        with self.store._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, query, filters, result_counts, created_at
                    FROM user_search_history
                    WHERE user_id = %s
                    ORDER BY created_at DESC, id DESC
                    LIMIT %s
                    """,
                    (user_id, limit),
                )
                return list(cur.fetchall())
