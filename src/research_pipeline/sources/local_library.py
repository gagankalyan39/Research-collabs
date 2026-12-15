"""Local / university library PDF ingestion and canonical local storage."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from research_pipeline.models import PaperMetadata, PaperSource
from research_pipeline.sources.base import (
    build_local_pdf_path,
    compute_sha256,
    is_valid_pdf_file,
)


def _load_sidecar_metadata(pdf_path: Path) -> dict[str, Any]:
    """Load optional JSON metadata placed beside a university library PDF."""
    candidates = [
        pdf_path.with_suffix(".meta.json"),
        pdf_path.with_suffix(".json"),
    ]
    for sidecar in candidates:
        if sidecar.is_file():
            data = json.loads(sidecar.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    return {}


def _clean_year(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value[:4].isdigit():
        return int(value[:4])
    return None


def ingest_local_pdf(
    source_path: Path,
    papers_dir: Path,
    *,
    source_name: PaperSource = "university_library",
    metadata_override: dict[str, Any] | None = None,
    copy_to_store: bool = True,
) -> PaperMetadata:
    """Validate a local/university PDF, store it canonically in `papers_dir`, and build metadata."""
    resolved = source_path.expanduser().resolve()
    if not is_valid_pdf_file(resolved):
        raise ValueError(f"Not a valid PDF file: {resolved}")

    sha256 = compute_sha256(resolved)
    sidecar = _load_sidecar_metadata(resolved)
    merged = {**sidecar, **(metadata_override or {})}

    title = str(merged.get("title") or resolved.stem.replace("_", " ").replace("-", " ")).strip()
    if copy_to_store:
        dest_path = build_local_pdf_path(papers_dir, source_name, sha256[:12], title)
        if not dest_path.exists():
            shutil.copy2(resolved, dest_path)
    else:
        dest_path = resolved

    raw_authors = merged.get("authors") or []
    authors = [str(a).strip() for a in raw_authors if str(a).strip()]

    extra_meta = {
        "original_path": str(resolved),
        "title_overridden": bool(merged.get("title")),
        **{
            k: v
            for k, v in merged.items()
            if k not in {
                "source_id",
                "doi",
                "arxiv_id",
                "openalex_id",
                "title",
                "authors",
                "abstract",
                "venue",
                "published_year",
                "published_date",
                "source_url",
            }
        },
    }

    return PaperMetadata(
        source=source_name,
        source_id=str(merged.get("source_id") or resolved.name),
        doi=merged.get("doi"),
        arxiv_id=merged.get("arxiv_id"),
        openalex_id=merged.get("openalex_id"),
        title=title,
        authors=authors,
        abstract=merged.get("abstract"),
        venue=merged.get("venue"),
        published_year=_clean_year(merged.get("published_year")),
        published_date=merged.get("published_date"),
        source_url=merged.get("source_url"),
        pdf_path=dest_path,
        sha256=sha256,
        extra_metadata=extra_meta,
    )


def scan_local_library(
    library_dir: Path,
    papers_dir: Path,
    *,
    source_name: PaperSource = "university_library",
    copy_to_store: bool = True,
) -> list[PaperMetadata]:
    """Recursively discover PDFs in `library_dir` and prepare them for extraction."""
    if not library_dir.exists():
        return []
    papers: list[PaperMetadata] = []
    for pdf_file in sorted(library_dir.rglob("*.pdf")):
        if pdf_file.is_file():
            papers.append(
                ingest_local_pdf(
                    pdf_file,
                    papers_dir,
                    source_name=source_name,
                    copy_to_store=copy_to_store,
                )
            )
    return papers
