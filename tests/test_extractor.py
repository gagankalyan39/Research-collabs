"""Tests for Stage 2 PyMuPDF extraction (text, abstract, sections, page info)."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from research_pipeline.extraction import extract_pdf


def _create_sample_paper_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page1 = doc.new_page()
    page1.insert_text((72, 72), "Scaling Local Vector Knowledge Stores", fontsize=18)
    page1.insert_text((72, 105), "Abstract", fontsize=13)
    page1.insert_text(
        (72, 125),
        "This paper investigates local research paper ingestion using PyMuPDF and pgvector.\n"
        "We demonstrate accurate section recovery and deterministic passage embeddings.",
        fontsize=10,
    )
    page1.insert_text((72, 175), "1. Introduction", fontsize=13)
    page1.insert_text(
        (72, 195),
        "Academic researchers accumulate hundreds of PDFs from OpenAlex, arXiv, and university libraries.\n"
        "Extracting clean structure before chunking improves downstream retrieval quality.",
        fontsize=10,
    )

    page2 = doc.new_page()
    page2.insert_text((72, 72), "2. Methodology", fontsize=13)
    page2.insert_text(
        (72, 95),
        "Each PDF is parsed page-by-page to preserve page spans and section titles.\n"
        "Passages are embedded into 384-dimensional vectors using BGE-small.",
        fontsize=10,
    )
    doc.set_metadata({"author": "Alice Researcher; Bob Engineer"})
    doc.save(path)
    doc.close()
    return path


def test_extract_pdf_extracts_title_abstract_sections_and_pages(tmp_path: Path) -> None:
    pdf_path = _create_sample_paper_pdf(tmp_path / "sample_paper.pdf")
    extracted = extract_pdf(pdf_path)

    assert extracted.page_count == 2
    assert len(extracted.pages) == 2
    assert extracted.title == "Scaling Local Vector Knowledge Stores"
    assert extracted.authors == ["Alice Researcher", "Bob Engineer"]
    assert extracted.abstract is not None
    assert "local research paper ingestion" in extracted.abstract

    section_titles = [sec.title for sec in extracted.sections]
    assert "Abstract" in section_titles
    assert "1. Introduction" in section_titles
    assert "2. Methodology" in section_titles

    meth = next(sec for sec in extracted.sections if sec.title == "2. Methodology")
    assert meth.page_start == 2
    assert meth.page_end == 2
    assert "384-dimensional vectors" in meth.text
