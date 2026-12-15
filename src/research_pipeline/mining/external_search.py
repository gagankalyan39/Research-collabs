"""Async live external scholarly search across OpenAlex, arXiv, and Semantic Scholar with caching & deduplication."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import math
import re
from typing import Any, Callable
import xml.etree.ElementTree as ET

import httpx
from psycopg.types.json import Jsonb

from research_pipeline.sources.arxiv import ARXIV_API_URL, normalize_arxiv_id
from research_pipeline.sources.openalex import OPENALEX_WORKS_URL, reconstruct_abstract

logger = logging.getLogger(__name__)

SEMANTIC_SCHOLAR_SEARCH_URL = "https://api.semanticscholar.org/graph/v1/paper/search"
SEMANTIC_SCHOLAR_FIELDS = (
    "paperId,title,abstract,year,publicationDate,authors,venue,"
    "externalIds,openAccessPdf,url,citationCount"
)
_ATOM_NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}


def _clean_doi(raw: str | None) -> str | None:
    if not raw or not str(raw).strip():
        return None
    val = str(raw).strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if val.lower().startswith(prefix):
            val = val[len(prefix) :]
            break
    val = val.strip().lower()
    return val or None


def _base_arxiv_id(raw: str | None) -> str:
    if not raw or not str(raw).strip():
        return ""
    norm = normalize_arxiv_id(str(raw).strip()).lower()
    return re.sub(r"v\d+$", "", norm)


def _norm_title(raw: str | None) -> str:
    clean = re.sub(r"\[(?:preprint|arxiv|pdf)\]$", "", (raw or "").strip(), flags=re.IGNORECASE)
    return re.sub(r"[^a-z0-9]+", " ", clean.lower()).strip()


def _title_tokens(raw: str | None) -> set[str]:
    return {t for t in _norm_title(raw).split() if len(t) > 2}


def _parse_year(val: Any) -> int | None:
    if val is None:
        return None
    m = re.match(r"^(\d{4})", str(val).strip())
    if not m:
        return None
    year = int(m.group(1))
    return year if 1800 <= year <= 2100 else None


def _build_cache_key(
    *,
    query: str,
    source: str | None,
    author: str | None,
    year_from: int | None,
    year_to: int | None,
    date_from: str | None,
    date_to: str | None,
    department: str | None,
) -> str:
    canonical = json.dumps(
        {
            "q": " ".join(query.lower().split()),
            "source": (source or "all").lower(),
            "author": (author or "").strip().lower(),
            "year_from": year_from,
            "year_to": year_to,
            "date_from": date_from or "",
            "date_to": date_to or "",
            "department": (department or "").strip().upper(),
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def parse_openalex_search_work(work: dict[str, Any]) -> dict[str, Any]:
    """Normalize an OpenAlex work payload into external search result dict."""
    raw_oa = str(work.get("id") or "")
    oa_id = raw_oa.rsplit("/", 1)[-1] if raw_oa else None
    ids = work.get("ids") or {}
    doi = _clean_doi(work.get("doi") or ids.get("doi"))

    arxiv_raw = ids.get("arxiv") or ""
    arxiv_id = normalize_arxiv_id(str(arxiv_raw)) if arxiv_raw else None
    if not arxiv_id and doi and doi.startswith("10.48550/arxiv."):
        arxiv_id = normalize_arxiv_id(doi.split("10.48550/arxiv.", 1)[1])

    authors = [
        str((a.get("author") or {}).get("display_name") or "").strip()
        for a in (work.get("authorships") or [])
        if str((a.get("author") or {}).get("display_name") or "").strip()
    ]
    abstract = reconstruct_abstract(work.get("abstract_inverted_index")) or ""
    best_oa = work.get("best_oa_location") or {}
    primary = work.get("primary_location") or {}
    oa_block = work.get("open_access") or {}

    pdf_candidates = [
        best_oa.get("pdf_url"),
        primary.get("pdf_url"),
        oa_block.get("oa_url"),
    ]
    open_access_pdf_url = next(
        (str(u).strip() for u in pdf_candidates if u and str(u).strip()),
        None,
    )
    if not open_access_pdf_url and arxiv_id:
        open_access_pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"

    landing_url = (
        str(primary.get("landing_page_url") or best_oa.get("landing_page_url") or "").strip()
        or (f"https://doi.org/{doi}" if doi else None)
        or (raw_oa or None)
    )
    venue = str(((primary.get("source") or {}).get("display_name")) or "").strip() or None
    pub_date = str(work.get("publication_date") or "").strip() or None
    year = _parse_year(work.get("publication_year") or pub_date)

    return {
        "record_id": f"oa:{oa_id or doi or _norm_title(work.get('title'))[:24]}",
        "item_type": "paper",
        "title": str(work.get("display_name") or work.get("title") or "Untitled Work").strip(),
        "authors": authors,
        "abstract": abstract,
        "source": "openalex",
        "sources": ["openalex"],
        "merged_sources": ["openalex"],
        "venue": venue,
        "published_year": year,
        "published_date": pub_date,
        "doi": doi,
        "arxiv_id": arxiv_id,
        "openalex_id": oa_id,
        "semantic_scholar_id": None,
        "citation_count": int(work.get("cited_by_count") or 0),
        "url": landing_url,
        "open_access_pdf_url": open_access_pdf_url,
    }


def parse_arxiv_search_xml(xml_text: str) -> list[dict[str, Any]]:
    """Parse arXiv Atom XML search response into normalized search records."""
    root = ET.fromstring(xml_text)
    results: list[dict[str, Any]] = []
    for entry in root.findall("atom:entry", _ATOM_NS):
        raw_id = (entry.findtext("atom:id", default="", namespaces=_ATOM_NS) or "").strip()
        if not raw_id or raw_id.endswith("/api/errors"):
            continue
        arxiv_id = normalize_arxiv_id(raw_id)
        title = " ".join((entry.findtext("atom:title", default="", namespaces=_ATOM_NS) or "").split())
        if not title or title.lower() == "error":
            continue
        abstract = " ".join((entry.findtext("atom:summary", default="", namespaces=_ATOM_NS) or "").split())
        authors = [
            " ".join((a.findtext("atom:name", default="", namespaces=_ATOM_NS) or "").split())
            for a in entry.findall("atom:author", _ATOM_NS)
        ]
        authors = [a for a in authors if a]
        pub_raw = (entry.findtext("atom:published", default="", namespaces=_ATOM_NS) or "").strip()
        pub_date = pub_raw[:10] if pub_raw else None
        year = _parse_year(pub_raw)
        doi = _clean_doi(entry.findtext("arxiv:doi", default="", namespaces=_ATOM_NS))

        pdf_url = None
        for link in entry.findall("atom:link", _ATOM_NS):
            if link.attrib.get("title") == "pdf":
                pdf_url = link.attrib.get("href")
                break
        if not pdf_url and arxiv_id:
            pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
        abs_url = f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else raw_id

        results.append(
            {
                "record_id": f"arxiv:{arxiv_id or _norm_title(title)[:24]}",
                "item_type": "paper",
                "title": title,
                "authors": authors,
                "abstract": abstract,
                "source": "arxiv",
                "sources": ["arxiv"],
                "merged_sources": ["arxiv"],
                "venue": "arXiv",
                "published_year": year,
                "published_date": pub_date,
                "doi": doi,
                "arxiv_id": arxiv_id,
                "openalex_id": None,
                "semantic_scholar_id": None,
                "citation_count": 0,
                "url": abs_url,
                "open_access_pdf_url": pdf_url,
            }
        )
    return results


def parse_semantic_scholar_work(item: dict[str, Any]) -> dict[str, Any]:
    """Normalize a Semantic Scholar Graph API work object."""
    s2_id = str(item.get("paperId") or "").strip() or None
    ext_ids = item.get("externalIds") or {}
    doi = _clean_doi(ext_ids.get("DOI"))
    arxiv_raw = ext_ids.get("ArXiv")
    arxiv_id = normalize_arxiv_id(str(arxiv_raw)) if arxiv_raw else None
    authors = [
        str(a.get("name") or "").strip()
        for a in (item.get("authors") or [])
        if str(a.get("name") or "").strip()
    ]
    oa_pdf = ((item.get("openAccessPdf") or {}).get("url")) or None
    if not oa_pdf and arxiv_id:
        oa_pdf = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
    pub_date = str(item.get("publicationDate") or "").strip() or None
    year = _parse_year(item.get("year") or pub_date)
    url = str(item.get("url") or "").strip() or (f"https://doi.org/{doi}" if doi else None)
    if not url and s2_id:
        url = f"https://www.semanticscholar.org/paper/{s2_id}"

    return {
        "record_id": f"s2:{s2_id or doi or _norm_title(item.get('title'))[:24]}",
        "item_type": "paper",
        "title": str(item.get("title") or "Untitled Paper").strip(),
        "authors": authors,
        "abstract": str(item.get("abstract") or "").strip(),
        "source": "semantic_scholar",
        "sources": ["semantic_scholar"],
        "merged_sources": ["semantic_scholar"],
        "venue": str(item.get("venue") or "").strip() or None,
        "published_year": year,
        "published_date": pub_date,
        "doi": doi,
        "arxiv_id": arxiv_id,
        "openalex_id": None,
        "semantic_scholar_id": s2_id,
        "citation_count": int(item.get("citationCount") or 0),
        "url": url,
        "open_access_pdf_url": oa_pdf,
    }


def _records_match(a: dict[str, Any], b: dict[str, Any]) -> str | None:
    """Return match reason if two external paper records refer to the same work."""
    if a.get("doi") and b.get("doi") and _clean_doi(a["doi"]) == _clean_doi(b["doi"]):
        return "exact_doi"
    if a.get("arxiv_id") and b.get("arxiv_id"):
        if _base_arxiv_id(a["arxiv_id"]) == _base_arxiv_id(b["arxiv_id"]):
            return "exact_arxiv_id"
    if a.get("openalex_id") and b.get("openalex_id") and str(a["openalex_id"]).lower() == str(b["openalex_id"]).lower():
        return "exact_openalex_id"

    na = _norm_title(a.get("title"))
    nb = _norm_title(b.get("title"))
    if na and nb and na == nb:
        return "normalized_title"

    ta = _title_tokens(a.get("title"))
    tb = _title_tokens(b.get("title"))
    if len(ta) >= 4 and len(tb) >= 4:
        jacc = len(ta & tb) / float(len(ta | tb))
        if jacc >= 0.85:
            ya = a.get("published_year")
            yb = b.get("published_year")
            if ya is None or yb is None or abs(int(ya) - int(yb)) <= 1:
                return "title_token_jaccard"
    return None


def deduplicate_and_merge_external(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Merge duplicate papers across OpenAlex, arXiv, Semantic Scholar, RSS & catalog."""
    clusters: list[dict[str, Any]] = []
    dup_hidden = 0

    for rec in records:
        matched_cluster: dict[str, Any] | None = None
        reason = "singleton"
        for existing in clusters:
            r = _records_match(existing, rec)
            if r:
                matched_cluster = existing
                reason = r
                break

        if matched_cluster is None:
            item = dict(rec)
            srcs = list(dict.fromkeys(item.get("merged_sources") or item.get("sources") or [item["source"]]))
            item["sources"] = srcs
            item["merged_sources"] = srcs
            item["duplicate_count"] = len(srcs)
            item["match_reasons"] = list(item.get("match_reasons") or ["live_external"])
            clusters.append(item)
        else:
            dup_hidden += 1
            for src in rec.get("merged_sources") or rec.get("sources") or [rec["source"]]:
                if src not in matched_cluster["merged_sources"]:
                    matched_cluster["merged_sources"].append(src)
            matched_cluster["sources"] = list(matched_cluster["merged_sources"])
            matched_cluster["duplicate_count"] = len(matched_cluster["merged_sources"])
            if reason not in matched_cluster["match_reasons"]:
                matched_cluster["match_reasons"].append(reason)
            if len(rec.get("abstract") or "") > len(matched_cluster.get("abstract") or ""):
                matched_cluster["abstract"] = rec["abstract"]
            if len(rec.get("authors") or []) > len(matched_cluster.get("authors") or []):
                matched_cluster["authors"] = list(rec["authors"])
            for field in ("doi", "arxiv_id", "openalex_id", "semantic_scholar_id", "open_access_pdf_url", "url", "venue", "published_date", "published_year", "library_paper_id"):
                if not matched_cluster.get(field) and rec.get(field):
                    matched_cluster[field] = rec[field]
            matched_cluster["citation_count"] = max(
                int(matched_cluster.get("citation_count") or 0),
                int(rec.get("citation_count") or 0),
            )

    return clusters, dup_hidden


def _score_external_item(item: dict[str, Any], clean_q: str) -> float:
    q_low = clean_q.lower().strip()
    tokens = [t for t in re.split(r"\W+", q_low) if len(t) > 1]
    title_low = (item.get("title") or "").lower()
    abs_low = (item.get("abstract") or "").lower()
    auth_low = " ".join(item.get("authors") or []).lower()

    if tokens:
        t_hits = sum(1 for tok in tokens if tok in title_low) / float(len(tokens))
        a_hits = sum(1 for tok in tokens if tok in abs_low or tok in auth_low) / float(len(tokens))
        phrase = 0.25 if q_low in title_low else (0.12 if q_low in abs_low else 0.0)
        text_score = min(1.0, 0.58 * t_hits + 0.30 * a_hits + phrase)
    else:
        text_score = 0.45

    cite_boost = min(0.2, math.log1p(max(0, int(item.get("citation_count") or 0))) / 35.0)
    multi_src_boost = min(0.12, max(0, len(item.get("merged_sources") or []) - 1) * 0.05)
    year = int(item.get("published_year") or 2020)
    recency = max(0.0, min(0.1, (year - 2016) * 0.01))
    return round(min(1.0, text_score * 0.8 + cite_boost + multi_src_boost + recency), 4)


class ExternalSearchService:
    """Concurrent live scholarly search across OpenAlex, arXiv & Semantic Scholar + local DB cache."""

    def __init__(
        self,
        store: Any,
        settings: Any,
        *,
        client_factory: Callable[[float], httpx.AsyncClient] | None = None,
    ) -> None:
        self.store = store
        self.settings = settings
        self._client_factory = client_factory

    def _make_client(self, timeout_s: float) -> httpx.AsyncClient:
        if self._client_factory is not None:
            return self._client_factory(timeout_s)
        return httpx.AsyncClient(
            timeout=timeout_s,
            follow_redirects=True,
            headers={"User-Agent": "ResearchCommonsXYZ/0.4 (+https://xyzuniversity.edu.in)"},
        )

    async def _query_openalex(
        self,
        client: httpx.AsyncClient,
        *,
        query: str,
        author: str | None,
        year_from: int | None,
        year_to: int | None,
        date_from: str | None,
        date_to: str | None,
        per_provider: int,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        params: dict[str, Any] = {
            "search": f"{query} {author}".strip() if author else query,
            "per-page": min(max(per_provider, 10), 40),
        }
        filters: list[str] = []
        if date_from:
            filters.append(f"from_publication_date:{date_from[:10]}")
        elif year_from:
            filters.append(f"from_publication_date:{year_from}-01-01")
        if date_to:
            filters.append(f"to_publication_date:{date_to[:10]}")
        elif year_to:
            filters.append(f"to_publication_date:{year_to}-12-31")
        if filters:
            params["filter"] = ",".join(filters)
        if getattr(self.settings, "openalex_email", None):
            params["mailto"] = self.settings.openalex_email
        if getattr(self.settings, "openalex_api_key", None):
            params["api_key"] = self.settings.openalex_api_key

        resp = await client.get(OPENALEX_WORKS_URL, params=params)
        if resp.status_code == 429:
            return [], {"status": "rate_limited", "count": 0, "warning": "OpenAlex rate limit reached."}
        resp.raise_for_status()
        works = resp.json().get("results") or []
        items = [parse_openalex_search_work(w) for w in works]
        return items, {"status": "ok", "count": len(items), "warning": None}

    async def _query_arxiv(
        self,
        client: httpx.AsyncClient,
        *,
        query: str,
        author: str | None,
        per_provider: int,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        parts = [f"all:{query}"] if query else []
        if author and author.strip():
            parts.append(f'au:"{author.strip()}"')
        search_expr = " AND ".join(parts) if parts else "all:research"
        params = {
            "search_query": search_expr,
            "start": 0,
            "max_results": min(max(per_provider, 10), 35),
            "sortBy": "relevance",
            "sortOrder": "descending",
        }
        resp = await client.get(ARXIV_API_URL, params=params)
        if resp.status_code == 429:
            return [], {"status": "rate_limited", "count": 0, "warning": "arXiv API rate limit reached."}
        resp.raise_for_status()
        items = parse_arxiv_search_xml(resp.text)
        return items, {"status": "ok", "count": len(items), "warning": None}

    async def _query_semantic_scholar(
        self,
        client: httpx.AsyncClient,
        *,
        query: str,
        author: str | None,
        year_from: int | None,
        year_to: int | None,
        per_provider: int,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        search_q = f"{query} {author}".strip() if author else query
        params: dict[str, Any] = {
            "query": search_q,
            "limit": min(max(per_provider, 10), 40),
            "fields": SEMANTIC_SCHOLAR_FIELDS,
        }
        if year_from or year_to:
            y1 = str(year_from) if year_from else ""
            y2 = str(year_to) if year_to else ""
            params["year"] = f"{y1}-{y2}"

        headers: dict[str, str] = {}
        api_key = getattr(self.settings, "semantic_scholar_api_key", None)
        if api_key and str(api_key).strip():
            headers["x-api-key"] = str(api_key).strip()

        resp = await client.get(SEMANTIC_SCHOLAR_SEARCH_URL, params=params, headers=headers)
        if resp.status_code == 429:
            return [], {
                "status": "rate_limited",
                "count": 0,
                "warning": "Semantic Scholar rate limit reached — showing other providers.",
            }
        resp.raise_for_status()
        data = resp.json().get("data") or []
        items = [parse_semantic_scholar_work(w) for w in data]
        return items, {"status": "ok", "count": len(items), "warning": None}

    def _load_cache(self, cache_key: str) -> dict[str, Any] | None:
        if not hasattr(self.store, "_connect"):
            return None
        try:
            with self.store._connect(with_vector=False) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT to_regclass('public.external_search_cache') AS reg")
                    if not (cur.fetchone() or {}).get("reg"):
                        return None
                    cur.execute(
                        """
                        SELECT payload
                        FROM external_search_cache
                        WHERE cache_key = %s AND expires_at > NOW()
                        LIMIT 1
                        """,
                        (cache_key,),
                    )
                    row = cur.fetchone()
                    return dict(row["payload"]) if row and row.get("payload") else None
        except Exception:
            return None

    def _save_cache(
        self,
        *,
        cache_key: str,
        source: str,
        query: str,
        filters: dict[str, Any],
        payload: dict[str, Any],
        ttl_seconds: int,
    ) -> None:
        if not hasattr(self.store, "_connect"):
            return
        try:
            expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
            with self.store._connect(with_vector=False) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT to_regclass('public.external_search_cache') AS reg")
                    if not (cur.fetchone() or {}).get("reg"):
                        return
                    cur.execute(
                        """
                        INSERT INTO external_search_cache
                            (cache_key, source, query_text, filters, payload, result_count, created_at, expires_at)
                        VALUES (%s, %s, %s, %s, %s, %s, NOW(), %s)
                        ON CONFLICT (cache_key) DO UPDATE SET
                            payload = EXCLUDED.payload,
                            result_count = EXCLUDED.result_count,
                            created_at = NOW(),
                            expires_at = EXCLUDED.expires_at
                        """,
                        (
                            cache_key,
                            source,
                            query,
                            Jsonb(filters),
                            Jsonb(payload),
                            len(payload.get("items") or []),
                            expires_at,
                        ),
                    )
                conn.commit()
        except Exception as exc:
            logger.debug("External search cache save skipped: %s", exc)

    def _query_local_external_and_rss(
        self,
        *,
        query: str,
        source: str | None,
        author: str | None,
        year_from: int | None,
        year_to: int | None,
        department: str | None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        """Query local external_catalog_records & rss_articles in PostgreSQL when available."""
        if not hasattr(self.store, "_connect"):
            return []
        items: list[dict[str, Any]] = []
        clean_src = (source or "").lower()
        q_like = f"%{query.lower()}%" if query else None
        try:
            with self.store._connect(with_vector=False) as conn:
                with conn.cursor() as cur:
                    if clean_src in ("", "all", "openalex", "arxiv", "semantic_scholar", "external_catalog"):
                        where = ["1=1"]
                        params: list[Any] = []
                        if clean_src in ("openalex", "arxiv", "semantic_scholar"):
                            where.append("LOWER(source) = %s")
                            params.append(clean_src)
                        if department:
                            where.append("UPPER(COALESCE(department, '')) = %s")
                            params.append(department.upper())
                        if year_from:
                            where.append("published_year >= %s")
                            params.append(year_from)
                        if year_to:
                            where.append("published_year <= %s")
                            params.append(year_to)
                        if q_like:
                            where.append("(LOWER(title) LIKE %s OR LOWER(COALESCE(abstract, '')) LIKE %s OR LOWER(authors::text) LIKE %s)")
                            params.extend([q_like, q_like, q_like])
                        cur.execute(
                            f"""
                            SELECT record_id, source, title, authors, abstract, doi, arxiv_id,
                                   openalex_id, published_year, department, citation_count, url
                            FROM external_catalog_records
                            WHERE {' AND '.join(where)}
                            ORDER BY citation_count DESC NULLS LAST, published_year DESC NULLS LAST
                            LIMIT %s
                            """,
                            tuple([*params, limit]),
                        )
                        for r in cur.fetchall():
                            row_authors = list(r.get("authors") or [])
                            if author and not any(author.lower() in a.lower() for a in row_authors):
                                continue
                            items.append(
                                {
                                    "record_id": str(r["record_id"]),
                                    "item_type": "paper",
                                    "title": r["title"],
                                    "authors": row_authors,
                                    "abstract": r.get("abstract") or "",
                                    "source": r["source"],
                                    "sources": [r["source"]],
                                    "merged_sources": [r["source"]],
                                    "venue": "External Catalog",
                                    "published_year": r.get("published_year"),
                                    "published_date": f"{r['published_year']}-01-01" if r.get("published_year") else None,
                                    "doi": _clean_doi(r.get("doi")),
                                    "arxiv_id": r.get("arxiv_id"),
                                    "openalex_id": r.get("openalex_id"),
                                    "semantic_scholar_id": None,
                                    "citation_count": int(r.get("citation_count") or 0),
                                    "url": r.get("url"),
                                    "open_access_pdf_url": (
                                        f"https://arxiv.org/pdf/{r['arxiv_id']}.pdf"
                                        if r.get("arxiv_id")
                                        else None
                                    ),
                                    "department": r.get("department"),
                                }
                            )

                    if clean_src in ("", "all", "rss") and not author:
                        where = ["1=1"]
                        params = []
                        if department:
                            where.append("UPPER(COALESCE(department, '')) = %s")
                            params.append(department.upper())
                        if q_like:
                            where.append("(LOWER(title) LIKE %s OR LOWER(COALESCE(summary, '')) LIKE %s)")
                            params.extend([q_like, q_like])
                        cur.execute(
                            f"""
                            SELECT article_id, feed_name, title, summary, url, department, tags, published_at
                            FROM rss_articles
                            WHERE {' AND '.join(where)}
                            ORDER BY published_at DESC NULLS LAST
                            LIMIT %s
                            """,
                            tuple([*params, limit]),
                        )
                        for r in cur.fetchall():
                            pub_at = str(r.get("published_at") or "")
                            items.append(
                                {
                                    "record_id": f"rss:{r['article_id']}",
                                    "item_type": "article",
                                    "title": r["title"],
                                    "authors": [r.get("feed_name") or "RSS Feed"],
                                    "abstract": r.get("summary") or "",
                                    "source": "rss",
                                    "sources": [f"rss:{r.get('feed_name') or 'feed'}"],
                                    "merged_sources": ["rss"],
                                    "venue": r.get("feed_name") or "Academic RSS",
                                    "published_year": _parse_year(pub_at),
                                    "published_date": pub_at[:10] if pub_at else None,
                                    "doi": None,
                                    "arxiv_id": None,
                                    "openalex_id": None,
                                    "semantic_scholar_id": None,
                                    "citation_count": 0,
                                    "url": r.get("url"),
                                    "open_access_pdf_url": None,
                                    "department": r.get("department"),
                                }
                            )
        except Exception as exc:
            logger.debug("Local catalog lookup skipped: %s", exc)
        return items

    def _annotate_library_presence(self, items: list[dict[str, Any]]) -> None:
        """Mark results that already exist in Chanakya Library public papers or shared university catalog."""
        if not items or not hasattr(self.store, "_connect"):
            return
        dois = {_clean_doi(it.get("doi")) for it in items if it.get("doi")}
        arxivs = {normalize_arxiv_id(str(it["arxiv_id"])).lower() for it in items if it.get("arxiv_id")}
        oas = {str(it["openalex_id"]).lower() for it in items if it.get("openalex_id")}
        titles = {_norm_title(it.get("title")) for it in items if it.get("title")}

        doi_map: dict[str, int] = {}
        arxiv_map: dict[str, int] = {}
        oa_map: dict[str, int] = {}
        title_map: dict[str, int] = {}
        catalog_keys: set[str] = set()

        try:
            with self.store._connect(with_vector=False) as conn:
                with conn.cursor() as cur:
                    if dois:
                        cur.execute(
                            "SELECT id, LOWER(doi) AS k FROM papers WHERE visibility = 'public' AND LOWER(doi) = ANY(%s)",
                            (list(dois),),
                        )
                        for r in cur.fetchall():
                            doi_map[str(r["k"])] = int(r["id"])
                    if arxivs:
                        cur.execute(
                            "SELECT id, LOWER(arxiv_id) AS k FROM papers WHERE visibility = 'public' AND LOWER(arxiv_id) = ANY(%s)",
                            (list(arxivs),),
                        )
                        for r in cur.fetchall():
                            arxiv_map[str(r["k"])] = int(r["id"])
                    if oas:
                        cur.execute(
                            "SELECT id, LOWER(openalex_id) AS k FROM papers WHERE visibility = 'public' AND LOWER(openalex_id) = ANY(%s)",
                            (list(oas),),
                        )
                        for r in cur.fetchall():
                            oa_map[str(r["k"])] = int(r["id"])
                    if titles:
                        cur.execute("SELECT id, title FROM papers WHERE visibility = 'public' LIMIT 1500")
                        for r in cur.fetchall():
                            nt = _norm_title(r["title"])
                            if nt in titles:
                                title_map[nt] = int(r["id"])
                    cur.execute("SELECT to_regclass('public.university_library_items') AS reg")
                    if (cur.fetchone() or {}).get("reg"):
                        cur.execute(
                            "SELECT LOWER(COALESCE(doi, '')) AS d, LOWER(COALESCE(arxiv_id, '')) AS a, LOWER(COALESCE(openalex_id, '')) AS o FROM university_library_items LIMIT 2000"
                        )
                        for r in cur.fetchall():
                            if r["d"]:
                                catalog_keys.add(f"d:{r['d']}")
                            if r["a"]:
                                catalog_keys.add(f"a:{r['a']}")
                            if r["o"]:
                                catalog_keys.add(f"o:{r['o']}")
        except Exception:
            return

        for it in items:
            pid = None
            d = _clean_doi(it.get("doi"))
            ax = normalize_arxiv_id(str(it["arxiv_id"])).lower() if it.get("arxiv_id") else None
            oa = str(it.get("openalex_id") or "").lower() or None
            nt = _norm_title(it.get("title"))

            if d and d in doi_map:
                pid = doi_map[d]
            elif ax and ax in arxiv_map:
                pid = arxiv_map[ax]
            elif oa and oa in oa_map:
                pid = oa_map[oa]
            elif nt and nt in title_map:
                pid = title_map[nt]

            in_shared = bool(
                pid
                or (d and f"d:{d}" in catalog_keys)
                or (ax and f"a:{ax}" in catalog_keys)
                or (oa and f"o:{oa}" in catalog_keys)
            )
            it["library_paper_id"] = pid
            it["already_in_library"] = in_shared

    async def search(
        self,
        *,
        query: str,
        source: str | None = None,
        author: str | None = None,
        year_from: int | None = None,
        year_to: int | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        department: str | None = None,
        limit: int = 12,
        offset: int = 0,
        refresh: bool = False,
        include_live: bool = True,
    ) -> dict[str, Any]:
        """Search external scholarly sources concurrently, merge/deduplicate, cache, and paginate."""
        clean_q = " ".join((query or "").split()).strip()
        clean_src = (source or "all").strip().lower()
        if clean_src == "":
            clean_src = "all"
        clean_author = author.strip() if author and author.strip() else None

        y_from = year_from or _parse_year(date_from)
        y_to = year_to or _parse_year(date_to)
        cache_key = _build_cache_key(
            query=clean_q,
            source=clean_src,
            author=clean_author,
            year_from=y_from,
            year_to=y_to,
            date_from=date_from,
            date_to=date_to,
            department=department,
        )

        if clean_q and include_live and not refresh:
            cached = self._load_cache(cache_key)
            if cached is not None:
                items = list(cached.get("items") or [])
                self._annotate_library_presence(items)
                return {
                    "query": clean_q,
                    "source": clean_src,
                    "total": len(items),
                    "merged_duplicates_hidden": int(cached.get("merged_duplicates_hidden") or 0),
                    "cached": True,
                    "provider_status": cached.get("provider_status") or {},
                    "warnings": list(cached.get("warnings") or []),
                    "items": items[offset : offset + limit],
                }

        provider_status: dict[str, Any] = {}
        warnings: list[str] = []
        raw_candidates: list[dict[str, Any]] = []

        # Include local external catalog / RSS entries where relevant
        local_candidates = self._query_local_external_and_rss(
            query=clean_q,
            source=clean_src,
            author=clean_author,
            year_from=y_from,
            year_to=y_to,
            department=department,
            limit=max(limit * 2, 24),
        )
        raw_candidates.extend(local_candidates)

        want_live = bool(clean_q) and include_live and clean_src in {"all", "openalex", "arxiv", "semantic_scholar"}
        if want_live:
            timeout_s = float(getattr(self.settings, "external_search_timeout_seconds", 8.0))
            per_provider = max(12, min(25, limit + offset + 8))
            providers_to_call: list[str] = []
            if clean_src in ("all", "openalex"):
                providers_to_call.append("openalex")
            if clean_src in ("all", "arxiv"):
                providers_to_call.append("arxiv")
            if clean_src in ("all", "semantic_scholar"):
                providers_to_call.append("semantic_scholar")

            async with self._make_client(timeout_s) as client:
                tasks = []
                for p in providers_to_call:
                    if p == "openalex":
                        tasks.append(
                            self._query_openalex(
                                client,
                                query=clean_q,
                                author=clean_author,
                                year_from=y_from,
                                year_to=y_to,
                                date_from=date_from,
                                date_to=date_to,
                                per_provider=per_provider,
                            )
                        )
                    elif p == "arxiv":
                        tasks.append(
                            self._query_arxiv(
                                client,
                                query=clean_q,
                                author=clean_author,
                                per_provider=per_provider,
                            )
                        )
                    else:
                        tasks.append(
                            self._query_semantic_scholar(
                                client,
                                query=clean_q,
                                author=clean_author,
                                year_from=y_from,
                                year_to=y_to,
                                per_provider=per_provider,
                            )
                        )

                outcomes = await asyncio.gather(*tasks, return_exceptions=True)
                for p, outcome in zip(providers_to_call, outcomes, strict=True):
                    if isinstance(outcome, BaseException):
                        msg = f"{p} unreachable ({type(outcome).__name__}). Showing available providers."
                        provider_status[p] = {"status": "error", "count": 0, "warning": msg}
                        warnings.append(msg)
                        logger.warning("External search provider %s failed: %s", p, outcome)
                    else:
                        rows, st = outcome
                        provider_status[p] = st
                        if st.get("warning"):
                            warnings.append(str(st["warning"]))
                        raw_candidates.extend(rows)

        # Apply author & year/date filters consistently across all sources (e.g. arXiv post-filter)
        filtered: list[dict[str, Any]] = []
        for rec in raw_candidates:
            if clean_author:
                authors_blob = " ".join(rec.get("authors") or []).lower()
                if clean_author.lower() not in authors_blob:
                    continue
            yr = rec.get("published_year")
            if y_from and yr is not None and int(yr) < int(y_from):
                continue
            if y_to and yr is not None and int(yr) > int(y_to):
                continue
            pub_date = rec.get("published_date")
            if date_from and len(date_from) == 10 and pub_date and pub_date < date_from:
                continue
            if date_to and len(date_to) == 10 and pub_date and pub_date > date_to:
                continue
            filtered.append(rec)

        merged, dup_hidden = deduplicate_and_merge_external(filtered)
        for item in merged:
            item["relevance_score"] = _score_external_item(item, clean_q)
        merged.sort(
            key=lambda x: (-float(x.get("relevance_score") or 0.0), -int(x.get("citation_count") or 0), x.get("title") or "")
        )

        self._annotate_library_presence(merged)

        # Cache merged results if query is non-empty and at least one live provider succeeded cleanly
        if clean_q and any(st.get("status") == "ok" for st in provider_status.values()):
            ttl = int(getattr(self.settings, "external_search_cache_ttl_seconds", 900))
            self._save_cache(
                cache_key=cache_key,
                source=clean_src,
                query=clean_q,
                filters={
                    "author": clean_author,
                    "year_from": y_from,
                    "year_to": y_to,
                    "date_from": date_from,
                    "date_to": date_to,
                    "department": department,
                },
                payload={
                    "items": merged,
                    "merged_duplicates_hidden": dup_hidden,
                    "provider_status": provider_status,
                    "warnings": warnings,
                },
                ttl_seconds=ttl,
            )

        return {
            "query": clean_q,
            "source": clean_src,
            "total": len(merged),
            "merged_duplicates_hidden": dup_hidden,
            "cached": False,
            "provider_status": provider_status,
            "warnings": warnings,
            "items": merged[offset : offset + limit],
        }
