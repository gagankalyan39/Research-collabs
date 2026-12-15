"""Shared utilities for downloading, validating, and naming local research PDFs."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import httpx

USER_AGENT = "ResearchKnowledgePipeline/0.1 (local-rag-ingestion)"
_INVALID_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def compute_sha256(file_path: Path, chunk_size: int = 1024 * 1024) -> str:
    """Return the lowercase hexadecimal SHA-256 digest of a file."""
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def sanitize_filename(value: str, max_length: int = 72) -> str:
    """Convert arbitrary text into a safe, concise filesystem filename stem."""
    cleaned = _INVALID_FILENAME_CHARS.sub("_", value.strip()).strip("._-")
    if not cleaned:
        return "paper"
    return cleaned[:max_length].rstrip("._-") or "paper"


def build_local_pdf_path(
    papers_dir: Path,
    source: str,
    identifier: str,
    title: str | None = None,
) -> Path:
    """Build the canonical local storage path for a downloaded or imported PDF."""
    source_dir = papers_dir / source
    source_dir.mkdir(parents=True, exist_ok=True)
    safe_id = sanitize_filename(identifier, max_length=48)
    if title:
        safe_title = sanitize_filename(title, max_length=60)
        filename = f"{safe_id}__{safe_title}.pdf"
    else:
        filename = f"{safe_id}.pdf"
    return source_dir / filename


def is_valid_pdf_bytes(header: bytes) -> bool:
    """Verify the leading bytes contain a PDF signature."""
    return b"%PDF-" in header[:1024]


def is_valid_pdf_file(file_path: Path) -> bool:
    """Verify an existing file on disk starts with a PDF magic header."""
    if not file_path.is_file() or file_path.stat().st_size < 16:
        return False
    with file_path.open("rb") as handle:
        return is_valid_pdf_bytes(handle.read(1024))


def download_pdf(
    url: str,
    dest_path: Path,
    *,
    client: httpx.Client | None = None,
    timeout: float = 45.0,
    headers: dict[str, str] | None = None,
    overwrite: bool = False,
) -> Path:
    """Download a PDF URL to `dest_path`, verifying PDF content before finalizing."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists() and not overwrite:
        if is_valid_pdf_file(dest_path):
            return dest_path
        dest_path.unlink(missing_ok=True)

    merged_headers = {"User-Agent": USER_AGENT, "Accept": "application/pdf,*/*;q=0.8"}
    if headers:
        merged_headers.update(headers)

    temp_path = dest_path.with_suffix(".pdf.part")
    temp_path.unlink(missing_ok=True)

    owns_client = client is None
    active_client = client or httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers=merged_headers,
    )
    try:
        with active_client.stream("GET", url, headers=merged_headers) as response:
            response.raise_for_status()
            first_chunk = True
            with temp_path.open("wb") as out:
                for chunk in response.iter_bytes(chunk_size=65536):
                    if not chunk:
                        continue
                    if first_chunk:
                        if not is_valid_pdf_bytes(chunk):
                            content_type = response.headers.get("content-type", "unknown")
                            raise ValueError(
                                f"URL did not return a PDF (content-type={content_type}): {url}"
                            )
                        first_chunk = False
                    out.write(chunk)

        if not is_valid_pdf_file(temp_path):
            raise ValueError(f"Downloaded file failed PDF validation: {url}")

        temp_path.replace(dest_path)
        return dest_path
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
    finally:
        if owns_client:
            active_client.close()
