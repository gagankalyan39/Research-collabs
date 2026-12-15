"""arXiv fetcher: query or fetch by ID and store PDFs locally."""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Iterable

import httpx

from research_pipeline.models import PaperMetadata
from research_pipeline.sources.base import (
    USER_AGENT,
    build_local_pdf_path,
    compute_sha256,
    download_pdf,
)

logger = logging.getLogger(__name__)

ARXIV_API_URL = "https://export.arxiv.org/api/query"
ATOM_NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
_ARXIV_ID_RE = re.compile(
    r"(?:https?://arxiv\.org/(?:abs|pdf)/|arXiv:)?([A-Za-z\-]+(?:\.[A-Za-z\-]+)?/\d{7}(?:v\d+)?|\d{4}\.\d{4,5}(?:v\d+)?)",
    re.IGNORECASE,
)


def normalize_arxiv_id(raw_id: str) -> str:
    """Extract canonical arXiv identifier from a URL, `arXiv:` prefix, or bare ID."""
    cleaned = raw_id.strip().removesuffix(".pdf")
    match = _ARXIV_ID_RE.search(cleaned)
    if match:
        return match.group(1)
    return cleaned


def _clean_whitespace(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(value.split())


def parse_arxiv_feed(xml_text: str) -> list[PaperMetadata]:
    """Parse an arXiv Atom API response into `PaperMetadata` records."""
    root = ET.fromstring(xml_text)
    papers: list[PaperMetadata] = []

    for entry in root.findall("atom:entry", ATOM_NS):
        entry_id = _clean_whitespace(entry.findtext("atom:id", default="", namespaces=ATOM_NS))
        title = _clean_whitespace(entry.findtext("atom:title", default="", namespaces=ATOM_NS))
        if not entry_id or not title:
            continue

        arxiv_id = normalize_arxiv_id(entry_id)
        abstract = _clean_whitespace(entry.findtext("atom:summary", default="", namespaces=ATOM_NS)) or None
        published_raw = _clean_whitespace(entry.findtext("atom:published", default="", namespaces=ATOM_NS))
        published_date = published_raw[:10] if published_raw else None
        published_year = int(published_date[:4]) if published_date and published_date[:4].isdigit() else None

        authors = [
            _clean_whitespace(author.findtext("atom:name", default="", namespaces=ATOM_NS))
            for author in entry.findall("atom:author", ATOM_NS)
        ]
        authors = [name for name in authors if name]

        doi_elem = entry.find("arxiv:doi", ATOM_NS)
        doi = _clean_whitespace(doi_elem.text) if doi_elem is not None and doi_elem.text else None

        journal_ref_elem = entry.find("arxiv:journal_ref", ATOM_NS)
        venue = (
            _clean_whitespace(journal_ref_elem.text)
            if journal_ref_elem is not None and journal_ref_elem.text
            else None
        )

        categories = [
            cat.attrib["term"]
            for cat in entry.findall("atom:category", ATOM_NS)
            if cat.attrib.get("term")
        ]

        pdf_url: str | None = None
        for link in entry.findall("atom:link", ATOM_NS):
            if link.attrib.get("title") == "pdf" or link.attrib.get("type") == "application/pdf":
                pdf_url = link.attrib.get("href")
                break
        if not pdf_url:
            pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
        elif pdf_url.startswith("http://"):
            pdf_url = "https://" + pdf_url[len("http://") :]

        papers.append(
            PaperMetadata(
                source="arxiv",
                source_id=arxiv_id,
                arxiv_id=arxiv_id,
                doi=doi,
                title=title,
                authors=authors,
                abstract=abstract,
                venue=venue or "arXiv",
                published_year=published_year,
                published_date=published_date,
                source_url=pdf_url,
                extra_metadata={"categories": categories, "abs_url": entry_id},
            )
        )

    return papers


def fetch_arxiv_papers(
    papers_dir: Path,
    *,
    query: str | None = None,
    arxiv_ids: Iterable[str] | None = None,
    max_results: int = 5,
    timeout: float = 45.0,
    overwrite: bool = False,
) -> list[PaperMetadata]:
    """Fetch matching arXiv metadata and download each PDF into `papers_dir/arxiv`."""
    normalized_ids = [normalize_arxiv_id(item) for item in (arxiv_ids or []) if item.strip()]
    if not query and not normalized_ids:
        raise ValueError("Provide either `query` or at least one `arxiv_ids` entry.")

    params: dict[str, str | int] = {"start": 0, "max_results": max(max_results, len(normalized_ids) or 1)}
    if normalized_ids:
        params["id_list"] = ",".join(normalized_ids)
    if query:
        params["search_query"] = query if ":" in query else f"all:{query}"
        params["sortBy"] = "relevance"
        params["sortOrder"] = "descending"

    headers = {"User-Agent": USER_AGENT}
    downloaded: list[PaperMetadata] = []
    with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
        response = client.get(ARXIV_API_URL, params=params)
        response.raise_for_status()
        candidates = parse_arxiv_feed(response.text)

        for paper in candidates:
            if not paper.source_url or not paper.arxiv_id:
                continue
            dest_path = build_local_pdf_path(
                papers_dir, "arxiv", paper.arxiv_id, paper.title
            )
            try:
                local_pdf = download_pdf(
                    paper.source_url,
                    dest_path,
                    client=client,
                    timeout=timeout,
                    overwrite=overwrite,
                )
            except Exception as exc:
                logger.warning("Failed downloading arXiv %s: %s", paper.arxiv_id, exc)
                continue

            paper.pdf_path = local_pdf
            paper.sha256 = compute_sha256(local_pdf)
            downloaded.append(paper)

    return downloaded
