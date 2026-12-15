"""Paper source fetchers for OpenAlex, arXiv, and local university libraries."""

from .arxiv import fetch_arxiv_papers, normalize_arxiv_id
from .local_library import ingest_local_pdf, scan_local_library
from .openalex import fetch_openalex_papers, reconstruct_abstract

__all__ = [
    "fetch_arxiv_papers",
    "fetch_openalex_papers",
    "ingest_local_pdf",
    "normalize_arxiv_id",
    "reconstruct_abstract",
    "scan_local_library",
]
