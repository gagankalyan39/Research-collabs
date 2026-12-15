"""Core data models shared across all stages of Pipeline A and Pipeline B."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

PaperSource = Literal["openalex", "arxiv", "university_library", "local"]


@dataclass(slots=True)
class PaperMetadata:
    """Metadata describing a research paper and its locally stored PDF."""

    source: PaperSource
    title: str
    pdf_path: Path | None = None
    sha256: str | None = None
    source_id: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    openalex_id: str | None = None
    authors: list[str] = field(default_factory=list)
    abstract: str | None = None
    venue: str | None = None
    published_year: int | None = None
    published_date: str | None = None
    source_url: str | None = None
    extra_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class PageText:
    """Extracted text and global character offsets for a single PDF page."""

    page_number: int
    text: str
    char_start: int
    char_end: int
    is_scanned: bool = False
    ocr_applied: bool = False


@dataclass(slots=True)
class SectionSpan:
    """Logical section discovered during PDF extraction."""

    title: str
    level: int
    page_start: int
    page_end: int
    char_start: int
    char_end: int
    text: str

    def to_summary_dict(self) -> dict[str, Any]:
        """Serialize section metadata without duplicating full body text."""
        return {
            "title": self.title,
            "level": self.level,
            "page_start": self.page_start,
            "page_end": self.page_end,
        }


@dataclass(slots=True)
class ExtractedDocument:
    """Output of Stage 2 (PyMuPDF extraction)."""

    title: str | None
    authors: list[str]
    abstract: str | None
    page_count: int
    pages: list[PageText]
    sections: list[SectionSpan]
    full_text: str
    pdf_metadata: dict[str, Any] = field(default_factory=dict)
    ocr_pages: list[int] = field(default_factory=list)


@dataclass(slots=True)
class PassageChunk:
    """Output of Stage 3 (overlapping passage chunking)."""

    chunk_index: int
    section_title: str | None
    page_start: int
    page_end: int
    char_start: int
    char_end: int
    token_count: int
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class IngestResult:
    """Summary returned after storing a paper and its passages in pgvector."""

    paper_id: int | None
    title: str
    source: str
    pdf_path: Path
    sha256: str
    page_count: int
    section_count: int
    passage_count: int
    skipped: bool = False
    reason: str | None = None


@dataclass(slots=True)
class RetrievedPassage:
    """A retrieved passage with paper provenance and citation label (Pipeline B)."""

    citation_id: str
    passage_id: int
    paper_id: int
    title: str
    authors: list[str]
    year: int | None
    doi: str | None
    arxiv_id: str | None
    openalex_id: str | None
    source: str
    source_id: str | None
    url: str | None
    pdf_path: str
    section_title: str | None
    page_start: int
    page_end: int
    passage: str
    similarity: float
    cited: bool = False


@dataclass(slots=True)
class AnswerResult:
    """Final Pipeline B response: grounded answer + verified citations + retrieved passages."""

    question: str
    answer: str
    sources: list[RetrievedPassage]
    verified_citations: list[str]
    model: str | None = None
    note: str | None = None
    intent: str | None = None
    provider: str | None = None
