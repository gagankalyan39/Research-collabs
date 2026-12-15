"""Tests for Stage 3 overlapping passage chunking."""

from __future__ import annotations

from research_pipeline.chunking import chunk_document
from research_pipeline.models import ExtractedDocument, PageText, SectionSpan


def test_chunk_document_creates_overlapping_passages_within_token_limit() -> None:
    sentences = [
        f"Sentence {idx} describes dense vector passage retrieval and local indexing methods cleanly."
        for idx in range(1, 25)
    ]
    page1_text = " ".join(sentences[:12])
    page2_text = " ".join(sentences[12:])
    full_text = f"{page1_text}\n\n{page2_text}"

    pages = [
        PageText(page_number=1, text=page1_text, char_start=0, char_end=len(page1_text)),
        PageText(
            page_number=2,
            text=page2_text,
            char_start=len(page1_text) + 2,
            char_end=len(full_text),
        ),
    ]
    sections = [
        SectionSpan(
            title="1. Introduction",
            level=1,
            page_start=1,
            page_end=2,
            char_start=0,
            char_end=len(full_text),
            text=full_text,
        )
    ]
    doc = ExtractedDocument(
        title="Chunking Test",
        authors=[],
        abstract=None,
        page_count=2,
        pages=pages,
        sections=sections,
        full_text=full_text,
    )

    chunks = chunk_document(doc, chunk_size_tokens=90, chunk_overlap_tokens=25, min_chunk_tokens=10)
    assert len(chunks) >= 3
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    assert all(c.section_title == "1. Introduction" for c in chunks)
    assert all(c.token_count <= 90 for c in chunks)
    assert chunks[0].page_start == 1
    assert chunks[-1].page_end == 2

    # Consecutive chunks should overlap in character offsets / shared sentences.
    assert chunks[1].char_start < chunks[0].char_end


def test_chunk_document_merges_tiny_heading_sections() -> None:
    text = "Report metadata\n\n1. Results\n\nThroughput stayed above 40 bookings/s across runs with zero duplicate allocations."
    pages = [PageText(page_number=1, text=text, char_start=0, char_end=len(text))]
    sec1_end = len("Report metadata")
    sec2_start = text.index("1. Results")
    sections = [
        SectionSpan(title="Report metadata", level=2, page_start=1, page_end=1, char_start=0, char_end=sec1_end, text="Report metadata"),
        SectionSpan(title="1. Results", level=1, page_start=1, page_end=1, char_start=sec2_start, char_end=len(text), text=text[sec2_start:]),
    ]
    doc = ExtractedDocument(
        title="Benchmark Report",
        authors=[],
        abstract=None,
        page_count=1,
        pages=pages,
        sections=sections,
        full_text=text,
    )
    chunks = chunk_document(doc, chunk_size_tokens=150, chunk_overlap_tokens=20, min_chunk_tokens=15)
    assert len(chunks) == 1
    assert "Report metadata" in chunks[0].text
    assert "Throughput stayed above 40" in chunks[0].text
    assert chunks[0].section_title == "1. Results"
