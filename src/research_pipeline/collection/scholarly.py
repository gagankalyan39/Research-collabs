"""Bulk scholarly paper collector (OpenAlex, arXiv, Semantic Scholar) -> data/library/."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import httpx
import pymupdf

from research_pipeline.collection.departments import CHANAKYA_DEPARTMENTS, DepartmentSpec
from research_pipeline.models import PaperMetadata
from research_pipeline.sources.arxiv import ARXIV_API_URL, ATOM_NS, parse_arxiv_feed
from research_pipeline.sources.base import (
    USER_AGENT,
    compute_sha256,
    download_pdf,
    sanitize_filename,
)
from research_pipeline.sources.openalex import OPENALEX_WORKS_URL, parse_openalex_work

logger = logging.getLogger(__name__)

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
SEMANTIC_SCHOLAR_SEARCH_URL = "https://api.semanticscholar.org/graph/v1/paper/search"


def _normalize_title_key(title: str | None) -> str:
    if not title:
        return ""
    return _NON_ALNUM_RE.sub("", title.lower())


def _short_oa_id(raw_id: str | None) -> str | None:
    if not raw_id:
        return None
    val = str(raw_id).strip().rstrip("/").rsplit("/", maxsplit=1)[-1]
    return val or None


def _extract_openalex_topics(work: dict[str, Any], default_topics: tuple[str, ...]) -> list[str]:
    topics: list[str] = []
    for item in (work.get("topics") or work.get("concepts") or [])[:6]:
        name = str(item.get("display_name") or "").strip()
        if name and name not in topics:
            topics.append(name)
    for t in default_topics:
        if t not in topics and len(topics) < 6:
            topics.append(t)
    return topics


def _validate_readable_pdf(pdf_path: Path, *, max_pages: int = 45, min_chars: int = 300) -> int | None:
    """Verify a PDF opens in PyMuPDF, is within page bounds, and contains extractable text."""
    try:
        doc = pymupdf.open(pdf_path)
    except Exception:
        return None
    try:
        if doc.is_encrypted or doc.page_count < 1 or doc.page_count > max_pages:
            return None
        sample_pages = min(3, doc.page_count)
        extracted_len = sum(len((doc[idx].get_text("text") or "").strip()) for idx in range(sample_pages))
        if extracted_len < min_chars:
            return None
        return int(doc.page_count)
    except Exception:
        return None
    finally:
        doc.close()


def _scan_existing_library(library_dir: Path) -> tuple[list[dict[str, Any]], set[str], set[str]]:
    """Inventory already-valid library PDFs + sidecars for resumable collection."""
    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_sha: set[str] = set()
    if not library_dir.exists():
        return records, seen_ids, seen_sha

    for pdf_path in sorted(library_dir.rglob("*.pdf")):
        if not pdf_path.is_file():
            continue
        meta_path = pdf_path.with_suffix(".meta.json")
        meta: dict[str, Any] = {}
        if meta_path.is_file():
            try:
                loaded = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    meta = loaded
            except Exception:
                meta = {}
        sha = str(meta.get("sha256") or compute_sha256(pdf_path))
        seen_sha.add(sha)
        for key in ("doi", "arxiv_id", "openalex_id", "source_id"):
            val = meta.get(key)
            if val:
                seen_ids.add(f"{key}:{str(val).lower()}")
        tkey = _normalize_title_key(meta.get("title") or pdf_path.stem)
        if tkey:
            seen_ids.add(f"title:{tkey}")

        records.append(
            {
                "paper_uid": meta.get("openalex_id") or meta.get("arxiv_id") or meta.get("source_id") or sha[:16],
                "original_source": meta.get("original_source") or "university_library",
                "source": "university_library",
                "source_id": meta.get("source_id") or pdf_path.name,
                "openalex_id": meta.get("openalex_id"),
                "arxiv_id": meta.get("arxiv_id"),
                "doi": meta.get("doi"),
                "title": meta.get("title") or pdf_path.stem.replace("_", " "),
                "authors": list(meta.get("authors") or []),
                "abstract": meta.get("abstract") or "",
                "venue": meta.get("venue"),
                "published_year": meta.get("published_year"),
                "published_date": meta.get("published_date"),
                "department": meta.get("department") or (pdf_path.parent.name if pdf_path.parent != library_dir else "GENERAL"),
                "topics": list(meta.get("topics") or []),
                "cited_by_count": int(meta.get("cited_by_count") or 0),
                "referenced_works": list(meta.get("referenced_works") or []),
                "source_url": meta.get("source_url"),
                "pdf_path": str(pdf_path.as_posix()),
                "sha256": sha,
                "page_count": meta.get("page_count"),
            }
        )
    return records, seen_ids, seen_sha


def _fetch_openalex_candidates(
    depts: tuple[DepartmentSpec, ...],
    raw_oa_dir: Path,
    *,
    api_key: str | None,
    email: str | None,
    per_dept_target: int = 120,
    timeout: float = 35.0,
) -> list[dict[str, Any]]:
    """Query OpenAlex across all departments, saving raw JSON responses verbatim."""
    raw_oa_dir.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": f"{USER_AGENT} mailto:{email}" if email else USER_AGENT}
    candidates: list[dict[str, Any]] = []

    with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
        for dept in depts:
            dept_candidates = 0
            for q_idx, query in enumerate(dept.openalex_queries):
                if dept_candidates >= per_dept_target:
                    break
                for page in (1, 2):
                    if dept_candidates >= per_dept_target:
                        break
                    params: dict[str, str | int] = {
                        "search": query,
                        "filter": "is_oa:true,has_abstract:true",
                        "per-page": 50,
                        "page": page,
                    }
                    if email:
                        params["mailto"] = email
                    if api_key:
                        params["api_key"] = api_key
                    try:
                        resp = client.get(OPENALEX_WORKS_URL, params=params)
                        resp.raise_for_status()
                        (raw_oa_dir / f"{dept.code}_q{q_idx}_p{page}.json").write_bytes(resp.content)
                        results = resp.json().get("results") or []
                    except Exception as exc:
                        logger.warning("OpenAlex fetch failed (%s q%d p%d): %s", dept.code, q_idx, page, exc)
                        break
                    if not results:
                        break

                    for work in results:
                        paper, pdf_urls = parse_openalex_work(work)
                        if paper.arxiv_id:
                            arxiv_pdf = f"https://arxiv.org/pdf/{paper.arxiv_id}.pdf"
                            if arxiv_pdf not in pdf_urls:
                                pdf_urls.insert(0, arxiv_pdf)
                        if not pdf_urls or not paper.abstract:
                            continue
                        refs = [
                            rid
                            for rid in (_short_oa_id(r) for r in (work.get("referenced_works") or []))
                            if rid
                        ]
                        candidates.append(
                            {
                                "paper": paper,
                                "pdf_urls": pdf_urls,
                                "original_source": "openalex",
                                "department": dept.code,
                                "topics": _extract_openalex_topics(work, dept.topics),
                                "cited_by_count": int(work.get("cited_by_count") or 0),
                                "referenced_works": refs,
                            }
                        )
                        dept_candidates += 1
                    time.sleep(0.15)
    return candidates


def _fetch_arxiv_candidates(
    depts: tuple[DepartmentSpec, ...],
    raw_arxiv_dir: Path,
    *,
    per_query_max: int = 55,
    timeout: float = 35.0,
) -> list[dict[str, Any]]:
    """Query arXiv Atom API across departments, preserving raw XML feeds unchanged."""
    raw_arxiv_dir.mkdir(parents=True, exist_ok=True)
    candidates: list[dict[str, Any]] = []

    with httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
        for dept in depts:
            for q_idx, query in enumerate(dept.arxiv_queries):
                params = {
                    "search_query": query,
                    "start": 0,
                    "max_results": per_query_max,
                    "sortBy": "relevance",
                    "sortOrder": "descending",
                }
                try:
                    resp = client.get(ARXIV_API_URL, params=params)
                    resp.raise_for_status()
                    (raw_arxiv_dir / f"{dept.code}_q{q_idx}.xml").write_bytes(resp.content)
                    parsed = parse_arxiv_feed(resp.text)
                except Exception as exc:
                    logger.warning("arXiv fetch failed (%s q%d): %s", dept.code, q_idx, exc)
                    parsed = []

                for paper in parsed:
                    if not paper.source_url or not paper.abstract:
                        continue
                    cats = list((paper.extra_metadata or {}).get("categories") or [])
                    topics = (cats + list(dept.topics))[:6]
                    candidates.append(
                        {
                            "paper": paper,
                            "pdf_urls": [paper.source_url],
                            "original_source": "arxiv",
                            "department": dept.code,
                            "topics": topics,
                            "cited_by_count": 0,
                            "referenced_works": [],
                        }
                    )
                time.sleep(1.1)
    return candidates


def _fetch_semantic_scholar_sample(
    raw_s2_dir: Path,
    *,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Best-effort Semantic Scholar sample (gracefully skips if rate-limited with 429)."""
    raw_s2_dir.mkdir(parents=True, exist_ok=True)
    queries = ("vector database retrieval", "record linkage entity resolution")
    collected: list[dict[str, Any]] = []
    status_log: list[str] = []

    with httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
        for idx, query in enumerate(queries):
            try:
                resp = client.get(
                    SEMANTIC_SCHOLAR_SEARCH_URL,
                    params={
                        "query": query,
                        "limit": 25,
                        "fields": "paperId,title,abstract,year,authors,citationCount,openAccessPdf,externalIds",
                    },
                )
                status_log.append(f"{query}:{resp.status_code}")
                if resp.status_code == 200:
                    (raw_s2_dir / f"sample_{idx}.json").write_bytes(resp.content)
                    collected.extend(resp.json().get("data") or [])
                elif resp.status_code == 429:
                    break
            except Exception as exc:
                status_log.append(f"{query}:ERR({exc})")
            time.sleep(1.0)
    return {"sampled_count": len(collected), "statuses": status_log, "records": collected}


def _download_one_candidate(
    cand: dict[str, Any],
    library_dir: Path,
    *,
    timeout: float = 35.0,
) -> dict[str, Any] | None:
    """Download candidate PDF into `data/library/<dept>/` and write `.meta.json` if valid."""
    paper: PaperMetadata = cand["paper"]
    dept = str(cand["department"])
    raw_id = paper.openalex_id or paper.arxiv_id or paper.source_id or _normalize_title_key(paper.title)[:16]
    safe_id = sanitize_filename(raw_id, max_length=32)
    safe_title = sanitize_filename(paper.title, max_length=56)
    dept_dir = library_dir / dept
    dept_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dept_dir / f"{safe_id}__{safe_title}.pdf"

    # Prefer fast reliable hosts first (arXiv before slow publisher mirrors).
    urls = sorted(
        cand["pdf_urls"],
        key=lambda u: (0 if "arxiv.org/" in u.lower() else 1),
    )

    saved_url: str | None = None
    for url in urls[:4]:
        for attempt in range(2):
            try:
                download_pdf(url, dest_path, timeout=timeout, overwrite=False)
                pages = _validate_readable_pdf(dest_path, max_pages=45, min_chars=300)
                if pages is None:
                    dest_path.unlink(missing_ok=True)
                    break
                saved_url = url
                sha = compute_sha256(dest_path)
                meta_payload = {
                    "title": paper.title,
                    "title_overridden": True,
                    "authors": paper.authors,
                    "abstract": paper.abstract,
                    "venue": paper.venue,
                    "published_year": paper.published_year,
                    "published_date": paper.published_date,
                    "source": "university_library",
                    "original_source": cand["original_source"],
                    "source_id": dest_path.name,
                    "doi": paper.doi,
                    "arxiv_id": paper.arxiv_id,
                    "openalex_id": paper.openalex_id,
                    "source_url": saved_url,
                    "department": dept,
                    "topics": cand["topics"],
                    "cited_by_count": cand["cited_by_count"],
                    "referenced_works": cand["referenced_works"],
                    "sha256": sha,
                    "page_count": pages,
                }
                dest_path.with_suffix(".meta.json").write_text(
                    json.dumps(meta_payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                return {
                    "paper_uid": paper.openalex_id or paper.arxiv_id or sha[:16],
                    **meta_payload,
                    "pdf_path": str(dest_path.as_posix()),
                }
            except httpx.HTTPStatusError as exc:
                dest_path.unlink(missing_ok=True)
                if exc.response.status_code in (429, 503) and attempt == 0:
                    time.sleep(1.5)
                    continue
                break
            except Exception:
                dest_path.unlink(missing_ok=True)
                break
    return None


def _build_citation_edges(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build directed citation edges from OpenAlex `referenced_works`, marking internal links."""
    by_oa_id: dict[str, dict[str, Any]] = {
        str(rec["openalex_id"]): rec for rec in records if rec.get("openalex_id")
    }
    edges: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for rec in records:
        citing_oa = rec.get("openalex_id")
        if not citing_oa:
            continue
        for cited_oa in rec.get("referenced_works") or []:
            cited_short = _short_oa_id(cited_oa)
            if not cited_short or cited_short == citing_oa:
                continue
            pair = (str(citing_oa), cited_short)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            internal = cited_short in by_oa_id
            edges.append(
                {
                    "citing_openalex_id": str(citing_oa),
                    "cited_openalex_id": cited_short,
                    "citing_sha256": rec["sha256"],
                    "cited_sha256": by_oa_id[cited_short]["sha256"] if internal else None,
                    "is_internal": internal,
                }
            )
    return edges


def collect_scholarly_library(
    library_dir: Path,
    raw_dir: Path,
    *,
    target_count: int = 560,
    openalex_api_key: str | None = None,
    openalex_email: str | None = None,
    max_workers: int = 6,
    timeout: float = 35.0,
) -> dict[str, Any]:
    """Collect `target_count` unique open-access research PDFs into `library_dir` across departments."""
    library_dir.mkdir(parents=True, exist_ok=True)
    existing_records, seen_ids, seen_sha = _scan_existing_library(library_dir)
    logger.info("Existing valid library PDFs: %d", len(existing_records))

    oa_cands = _fetch_openalex_candidates(
        CHANAKYA_DEPARTMENTS,
        raw_dir / "openalex",
        api_key=openalex_api_key,
        email=openalex_email,
        per_dept_target=150,
        timeout=timeout,
    )
    ax_cands = _fetch_arxiv_candidates(
        CHANAKYA_DEPARTMENTS,
        raw_dir / "arxiv",
        per_query_max=75,
        timeout=timeout,
    )
    s2_summary = _fetch_semantic_scholar_sample(raw_dir / "semantic_scholar", timeout=15.0)

    # Round-robin candidates by department (mixing arXiv + OpenAlex, preferring items with OA + references).
    by_dept: dict[str, list[dict[str, Any]]] = {d.code: [] for d in CHANAKYA_DEPARTMENTS}
    # Put arXiv and OpenAlex works backed by arXiv first (fast/reliable), then general OpenAlex OA PDFs.
    combined = oa_cands + ax_cands
    combined.sort(
        key=lambda c: (
            0 if any("arxiv.org/" in u.lower() for u in c["pdf_urls"]) else 1,
            -len(c.get("referenced_works") or []),
            -int(c.get("cited_by_count") or 0),
        )
    )

    unique_candidates: list[dict[str, Any]] = []
    local_seen = set(seen_ids)
    for cand in combined:
        p: PaperMetadata = cand["paper"]
        keys = []
        if p.doi:
            keys.append(f"doi:{p.doi.lower()}")
        if p.arxiv_id:
            keys.append(f"arxiv_id:{p.arxiv_id.lower()}")
        if p.openalex_id:
            keys.append(f"openalex_id:{p.openalex_id.lower()}")
        tkey = _normalize_title_key(p.title)
        if tkey:
            keys.append(f"title:{tkey}")
        if not keys or any(k in local_seen for k in keys):
            continue
        local_seen.update(keys)
        by_dept[cand["department"]].append(cand)

    max_dept_len = max((len(v) for v in by_dept.values()), default=0)
    for idx in range(max_dept_len):
        for dept in CHANAKYA_DEPARTMENTS:
            items = by_dept[dept.code]
            if idx < len(items):
                unique_candidates.append(items[idx])

    collected = list(existing_records)
    sha_lock = threading.Lock()
    needed = max(0, target_count - len(collected))

    if needed > 0 and unique_candidates:
        logger.info(
            "Downloading up to %d additional PDFs from %d deduplicated candidates...",
            needed,
            len(unique_candidates),
        )
        batch_cursor = 0
        chunk_size = max_workers * 3
        while len(collected) < target_count and batch_cursor < len(unique_candidates):
            batch = unique_candidates[batch_cursor : batch_cursor + chunk_size]
            batch_cursor += chunk_size
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futures = [
                    pool.submit(_download_one_candidate, cand, library_dir, timeout=timeout)
                    for cand in batch
                ]
                for fut in as_completed(futures):
                    rec = fut.result()
                    if not rec:
                        continue
                    with sha_lock:
                        if rec["sha256"] in seen_sha:
                            try:
                                Path(rec["pdf_path"]).unlink(missing_ok=True)
                                Path(rec["pdf_path"]).with_suffix(".meta.json").unlink(missing_ok=True)
                            except Exception:
                                pass
                            continue
                        seen_sha.add(rec["sha256"])
                        collected.append(rec)
                        if len(collected) % 50 == 0 or len(collected) >= target_count:
                            logger.info("Library PDF progress: %d / %d", len(collected), target_count)

    # Also build external_catalog_clean from all retrieved scholarly candidate metadata + collected records
    citation_edges = _build_citation_edges(collected)
    return {
        "papers": collected,
        "citation_edges": citation_edges,
        "openalex_candidates": len(oa_cands),
        "arxiv_candidates": len(ax_cands),
        "semantic_scholar": {k: v for k, v in s2_summary.items() if k != "records"},
    }
