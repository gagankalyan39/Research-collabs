"""Tests for OpenAlex, arXiv, and local/university library paper sources."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from research_pipeline.sources.arxiv import normalize_arxiv_id, parse_arxiv_feed
from research_pipeline.sources.base import is_valid_pdf_bytes
from research_pipeline.sources.local_library import ingest_local_pdf, scan_local_library
from research_pipeline.sources.openalex import (
    _build_openalex_params,
    parse_openalex_work,
    reconstruct_abstract,
)


def test_normalize_arxiv_id() -> None:
    assert normalize_arxiv_id("https://arxiv.org/abs/1706.03762") == "1706.03762"
    assert normalize_arxiv_id("https://arxiv.org/pdf/2305.10601v2.pdf") == "2305.10601v2"
    assert normalize_arxiv_id("arXiv:2401.00001") == "2401.00001"


def test_parse_arxiv_feed() -> None:
    xml_feed = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
      <entry>
        <id>http://arxiv.org/abs/1706.03762v7</id>
        <published>2017-06-12T17:57:34Z</published>
        <title>Attention Is All You Need</title>
        <summary>The dominant sequence transduction models are based on complex recurrent networks.</summary>
        <author><name>Ashish Vaswani</name></author>
        <author><name>Noam Shazeer</name></author>
        <arxiv:doi>10.5555/3295222.3295349</arxiv:doi>
        <link title="pdf" href="http://arxiv.org/pdf/1706.03762v7" type="application/pdf"/>
        <category term="cs.CL"/>
      </entry>
    </feed>
    """
    papers = parse_arxiv_feed(xml_feed)
    assert len(papers) == 1
    paper = papers[0]
    assert paper.arxiv_id == "1706.03762v7"
    assert paper.title == "Attention Is All You Need"
    assert paper.authors == ["Ashish Vaswani", "Noam Shazeer"]
    assert paper.published_year == 2017
    assert paper.source_url == "https://arxiv.org/pdf/1706.03762v7"
    assert paper.doi == "10.5555/3295222.3295349"


def test_reconstruct_openalex_abstract_and_parse_work() -> None:
    inv_idx = {"Retrieval": [0], "augmented": [1], "generation": [2], "improves": [3], "accuracy.": [4]}
    assert reconstruct_abstract(inv_idx) == "Retrieval augmented generation improves accuracy."

    work = {
        "id": "https://openalex.org/W2741809807",
        "doi": "https://doi.org/10.1234/example",
        "title": "Sample OpenAlex Paper",
        "publication_year": 2024,
        "publication_date": "2024-05-10",
        "authorships": [{"author": {"display_name": "Ada Lovelace"}}],
        "primary_location": {"source": {"display_name": "Journal of Testing"}},
        "best_oa_location": {"pdf_url": "https://example.org/sample.pdf"},
        "locations": [],
        "abstract_inverted_index": inv_idx,
    }
    meta, candidates = parse_openalex_work(work)
    assert meta.openalex_id == "W2741809807"
    assert meta.doi == "10.1234/example"
    assert meta.authors == ["Ada Lovelace"]
    assert meta.venue == "Journal of Testing"
    assert meta.abstract == "Retrieval augmented generation improves accuracy."
    assert candidates == ["https://example.org/sample.pdf"]

    params = _build_openalex_params(email="research@example.edu", api_key="test-key", extra={"per-page": 5})
    assert params == {"per-page": 5, "mailto": "research@example.edu", "api_key": "test-key"}


def test_local_library_ingest_and_pdf_validation(tmp_path: Path) -> None:
    assert is_valid_pdf_bytes(b"%PDF-1.7\n...") is True
    assert is_valid_pdf_bytes(b"<html>Paywall</html>") is False

    lib_dir = tmp_path / "library"
    papers_dir = tmp_path / "papers"
    lib_dir.mkdir()

    fake_pdf = lib_dir / "university_sample.pdf"
    fake_pdf.write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n")
    sidecar = lib_dir / "university_sample.meta.json"
    sidecar.write_text(
        json.dumps({"title": "Library Paper Title", "authors": ["Grace Hopper"], "published_year": 2023}),
        encoding="utf-8",
    )

    bad_pdf = lib_dir / "broken.pdf"
    bad_pdf.write_text("<html>not a pdf</html>", encoding="utf-8")
    with pytest.raises(ValueError, match="Not a valid PDF"):
        ingest_local_pdf(bad_pdf, papers_dir)

    bad_pdf.unlink()
    scanned = scan_local_library(lib_dir, papers_dir)
    assert len(scanned) == 1
    assert scanned[0].title == "Library Paper Title"
    assert scanned[0].authors == ["Grace Hopper"]
    assert scanned[0].published_year == 2023
    assert scanned[0].pdf_path is not None and scanned[0].pdf_path.is_file()
    assert scanned[0].pdf_path.parent.name == "university_library"
