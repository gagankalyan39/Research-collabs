"""Stage 2: Extract text, abstract, sections, and page info using PyMuPDF."""

from __future__ import annotations

from research_pipeline.extraction.pymupdf_extractor import extract_pdf

__all__ = ["extract_pdf"]
