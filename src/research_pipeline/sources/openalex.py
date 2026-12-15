"""OpenAlex fetcher: search open-access research works and download PDFs locally."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Iterable

import httpx

from research_pipeline.models import PaperMetadata
from research_pipeline.sources.arxiv import normalize_arxiv_id
from research_pipeline.sources.base import (
    USER_AGENT,
    build_local_pdf_path,
    compute_sha256,
    download_pdf,
)

logger = logging.getLogger(__name__)

OPENALEX_WORKS_URL = "https://api.openalex.org/works"


def reconstruct_abstract(inverted_index: dict[str, list[int]] | None) -> str | None:
    """Reconstruct plain abstract text from an OpenAlex inverted index."""
    if not inverted_index:
        return None
    positioned_words: list[tuple[int, str]] = []
    for word, positions in inverted_index.items():
        for pos in positions:
            positioned_words.append((pos, word))
    if not positioned_words:
        return None
    positioned_words.sort(key=lambda pair: pair[0])
    return " ".join(word for _, word in positioned_words).strip() or None


def _short_openalex_id(raw_id: str | None) -> str | None:
    if not raw_id:
        return None
    return raw_id.rstrip("/").rsplit("/", maxsplit=1)[-1]


def _extract_pdf_candidates(work: dict[str, Any]) -> list[str]:
    """Gather candidate PDF URLs ordered by reliability."""
    candidates: list[str] = []

    def _add(url: str | None) -> None:
        if url and url not in candidates:
            candidates.append(url)

    best_oa = work.get("best_oa_location") or {}
    _add(best_oa.get("pdf_url"))

    for loc in work.get("locations") or []:
        _add(loc.get("pdf_url"))

    oa_info = work.get("open_access") or {}
    oa_url = oa_info.get("oa_url")
    if oa_url and (oa_url.lower().endswith(".pdf") or "arxiv.org/pdf" in oa_url.lower()):
        _add(oa_url)

    return candidates


def parse_openalex_work(work: dict[str, Any]) -> tuple[PaperMetadata, list[str]]:
    """Map an OpenAlex work JSON object into `PaperMetadata` and PDF URL candidates."""
    oa_id = _short_openalex_id(work.get("id")) or "unknown"
    ids = work.get("ids") or {}
    raw_doi = work.get("doi") or ids.get("doi")
    doi = raw_doi.replace("https://doi.org/", "").strip() if raw_doi else None

    arxiv_id: str | None = None
    for loc in work.get("locations") or []:
        landing = str(loc.get("landing_page_url") or "")
        pdf_url = str(loc.get("pdf_url") or "")
        if "arxiv.org/" in landing or "arxiv.org/" in pdf_url:
            arxiv_id = normalize_arxiv_id(pdf_url or landing)
            break

    authors = [
        authorship["author"]["display_name"]
        for authorship in (work.get("authorships") or [])
        if (authorship.get("author") or {}).get("display_name")
    ]

    primary_location = work.get("primary_location") or {}
    source_obj = primary_location.get("source") or {}
    venue = source_obj.get("display_name")

    candidates = _extract_pdf_candidates(work)
    metadata = PaperMetadata(
        source="openalex",
        source_id=oa_id,
        openalex_id=oa_id,
        doi=doi,
        arxiv_id=arxiv_id,
        title=(work.get("title") or work.get("display_name") or oa_id).strip(),
        authors=authors,
        abstract=reconstruct_abstract(work.get("abstract_inverted_index")),
        venue=venue,
        published_year=work.get("publication_year"),
        published_date=work.get("publication_date"),
        source_url=candidates[0] if candidates else None,
        extra_metadata={
            "cited_by_count": work.get("cited_by_count"),
            "type": work.get("type"),
            "openalex_url": work.get("id"),
        },
    )
    return metadata, candidates


def _build_openalex_params(
    *,
    email: str | None = None,
    api_key: str | None = None,
    extra: dict[str, str | int] | None = None,
) -> dict[str, str | int]:
    """Build OpenAlex API query params without exposing API keys to third-party PDF hosts."""
    params: dict[str, str | int] = dict(extra or {})
    if email:
        params["mailto"] = email
    if api_key:
        params["api_key"] = api_key
    return params


def fetch_openalex_papers(
    papers_dir: Path,
    *,
    query: str | None = None,
    work_ids: Iterable[str] | None = None,
    max_results: int = 5,
    email: str | None = None,
    api_key: str | None = None,
    timeout: float = 45.0,
    overwrite: bool = False,
) -> list[PaperMetadata]:
    """Query OpenAlex works, download open-access PDFs locally, and return metadata."""
    cleaned_ids = [_short_openalex_id(wid) for wid in (work_ids or []) if wid.strip()]
    cleaned_ids = [wid for wid in cleaned_ids if wid]
    if not query and not cleaned_ids:
        raise ValueError("Provide either `query` or at least one OpenAlex work ID.")

    headers = {"User-Agent": f"{USER_AGENT} mailto:{email}" if email else USER_AGENT}
    raw_works: list[dict[str, Any]] = []

    with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
        if cleaned_ids:
            params = _build_openalex_params(email=email, api_key=api_key)
            for wid in cleaned_ids:
                resp = client.get(f"{OPENALEX_WORKS_URL}/{wid}", params=params)
                resp.raise_for_status()
                raw_works.append(resp.json())
        else:
            # Fetch extra candidates since some OA links may resolve to HTML landing pages.
            per_page = min(max(max_results * 3, max_results), 50)
            params = _build_openalex_params(
                email=email,
                api_key=api_key,
                extra={
                    "search": query or "",
                    "filter": "is_oa:true",
                    "per-page": per_page,
                },
            )
            resp = client.get(OPENALEX_WORKS_URL, params=params)
            resp.raise_for_status()
            raw_works = resp.json().get("results") or []

        downloaded: list[PaperMetadata] = []
        for work in raw_works:
            if not cleaned_ids and len(downloaded) >= max_results:
                break
            paper, candidates = parse_openalex_work(work)
            if not candidates:
                logger.info("Skipping OpenAlex %s (no open-access PDF URL).", paper.openalex_id)
                continue

            dest_path = build_local_pdf_path(
                papers_dir, "openalex", paper.openalex_id or "work", paper.title
            )
            saved_path: Path | None = None
            for candidate_url in candidates:
                try:
                    saved_path = download_pdf(
                        candidate_url,
                        dest_path,
                        client=client,
                        timeout=timeout,
                        overwrite=overwrite,
                    )
                    paper.source_url = candidate_url
                    break
                except Exception as exc:
                    logger.debug(
                        "Candidate PDF failed for OpenAlex %s (%s): %s",
                        paper.openalex_id,
                        candidate_url,
                        exc,
                    )

            if not saved_path:
                logger.warning("Could not download valid PDF for OpenAlex %s.", paper.openalex_id)
                continue

            paper.pdf_path = saved_path
            paper.sha256 = compute_sha256(saved_path)
            downloaded.append(paper)

    return downloaded
