"""Integration tests for Pipeline A (up to local storage)."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from research_pipeline.config import Settings
from research_pipeline.pipeline import ResearchIngestionPipeline


class _StubEmbedder:
    """Deterministic 384-d embedder used to verify pipeline wiring offline."""

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [[float(idx + 1) / 1000.0] + [0.0] * 383 for idx, _ in enumerate(texts)]


class _InMemoryStore:
    """In-memory stand-in for PostgresVectorStore to test pipeline orchestration cleanly."""

    def __init__(self) -> None:
        self.schema_ensured = False
        self.papers: dict[str, dict] = {}
        self.passages: dict[int, list] = {}
        self._next_id = 1

    def ensure_schema(self) -> None:
        self.schema_ensured = True

    def get_paper_id_by_sha256(self, sha256: str) -> int | None:
        existing = self.papers.get(sha256)
        return existing["id"] if existing else None

    def upsert_paper_with_passages(self, paper, extracted, passages, embeddings) -> int:
        paper_id = self.get_paper_id_by_sha256(paper.sha256) or self._next_id
        if paper_id == self._next_id:
            self._next_id += 1
        self.papers[paper.sha256] = {
            "id": paper_id,
            "paper": paper,
            "extracted": extracted,
        }
        self.passages[paper_id] = list(zip(passages, embeddings, strict=True))
        return paper_id


def test_pipeline_end_to_end_with_local_pdf(tmp_path: Path) -> None:
    pdf_src = tmp_path / "inbox" / "local_paper.pdf"
    pdf_src.parent.mkdir(parents=True)

    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "Local Research Paper Storage", fontsize=18)
    p1.insert_text((72, 105), "Abstract", fontsize=13)
    p1.insert_text(
        (72, 125),
        "We store research papers locally alongside 384-d embeddings in PostgreSQL pgvector.",
        fontsize=10,
    )
    p1.insert_text((72, 170), "1. Introduction", fontsize=13)
    p1.insert_text(
        (72, 190),
        "Pipeline A extracts text, sections, pages, chunks passages, and stores vectors locally.",
        fontsize=10,
    )
    doc.save(pdf_src)
    doc.close()

    settings = Settings(
        data_dir=tmp_path / "data",
        papers_dir=tmp_path / "data" / "papers",
        library_inbox_dir=tmp_path / "data" / "library",
        chunk_size_tokens=120,
        chunk_overlap_tokens=20,
        min_chunk_tokens=5,
    )
    store = _InMemoryStore()
    pipeline = ResearchIngestionPipeline(settings, embedder=_StubEmbedder(), store=store)  # type: ignore[arg-type]

    first = pipeline.ingest_local_pdf(pdf_src, source="university_library")
    assert store.schema_ensured is True
    assert first.skipped is False
    assert first.paper_id == 1
    assert first.page_count == 1
    assert first.section_count >= 2
    assert first.passage_count >= 1
    assert first.pdf_path.exists()
    assert len(store.passages[1][0][1]) == 384

    # Re-ingesting identical PDF skips duplicate work via SHA-256 check.
    second = pipeline.ingest_local_pdf(pdf_src, source="university_library")
    assert second.skipped is True
    assert second.paper_id == 1
