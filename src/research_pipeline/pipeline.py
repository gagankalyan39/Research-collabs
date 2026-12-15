"""Pipeline A orchestrator: Source -> PyMuPDF -> Chunking -> BGE-small -> pgvector."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
from pathlib import Path
from typing import Any, Iterable

from research_pipeline.chunking import chunk_document
from research_pipeline.config import Settings
from research_pipeline.embedding import BgeSmallEmbedder, build_embedder
from research_pipeline.extraction import extract_pdf
from research_pipeline.models import ExtractedDocument, IngestResult, PaperMetadata, PaperSource, PassageChunk
from research_pipeline.sources import (
    fetch_arxiv_papers,
    fetch_openalex_papers,
    ingest_local_pdf,
    scan_local_library,
)
from research_pipeline.sources.base import compute_sha256
from research_pipeline.storage import PostgresVectorStore

logger = logging.getLogger(__name__)


class ResearchIngestionPipeline:
    """Runs Pipeline A from paper acquisition through local PostgreSQL + pgvector storage."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        embedder: BgeSmallEmbedder | None = None,
        store: PostgresVectorStore | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self.settings.ensure_directories()
        self.embedder = embedder or build_embedder(self.settings)
        self.store = store or PostgresVectorStore(
            self.settings.database_url,
            embedding_dim=self.settings.embedding_dimension,
        )

    def init_storage(self) -> None:
        """Ensure local folders and PostgreSQL + pgvector tables/indexes exist."""
        self.settings.ensure_directories()
        self.store.ensure_schema()

    def _extract_chunk_and_build_inputs(
        self, paper: PaperMetadata
    ) -> tuple[PaperMetadata, ExtractedDocument, list[PassageChunk], list[str]]:
        """Run Stages 2-3 (PyMuPDF extract -> overlapping chunker) and prepare BGE strings."""
        extracted = extract_pdf(paper.pdf_path, ocr_enabled=self.settings.ocr_enabled)  # type: ignore[arg-type]
        if extracted.title and (
            not paper.title or paper.source in {"university_library", "local"}
        ):
            # Prefer embedded/visual PDF title for local PDFs unless explicitly overridden.
            if not paper.extra_metadata.get("title_overridden"):
                paper.title = extracted.title
        if not paper.authors and extracted.authors:
            paper.authors = extracted.authors
        if not paper.abstract and extracted.abstract:
            paper.abstract = extracted.abstract

        chunks = chunk_document(
            extracted,
            chunk_size_tokens=self.settings.chunk_size_tokens,
            chunk_overlap_tokens=self.settings.chunk_overlap_tokens,
            min_chunk_tokens=self.settings.min_chunk_tokens,
        )

        # Anchor passages to paper title & section when missing from chunk text.
        embed_inputs: list[str] = []
        for chunk in chunks:
            prefix_parts: list[str] = []
            if paper.title and paper.title.lower() not in chunk.text[:160].lower():
                prefix_parts.append(paper.title)
            if (
                chunk.section_title
                and chunk.section_title.lower() not in chunk.text[:120].lower()
            ):
                prefix_parts.append(chunk.section_title)
            if prefix_parts:
                embed_inputs.append(f"{' — '.join(prefix_parts)}\n{chunk.text}")
            else:
                embed_inputs.append(chunk.text)
        return paper, extracted, chunks, embed_inputs

    def process_paper(
        self,
        paper: PaperMetadata,
        *,
        force: bool = False,
        owner_user_id: str | None = None,
        visibility: str = "public",
        file_size_bytes: int | None = None,
    ) -> IngestResult:
        """Run Stages 2-5 (Extract -> Chunk -> Embed -> Store) on a local PDF."""
        if not paper.pdf_path or not paper.pdf_path.is_file():
            raise FileNotFoundError(f"Local PDF not found for paper '{paper.title}': {paper.pdf_path}")

        if not paper.sha256:
            paper.sha256 = compute_sha256(paper.pdf_path)

        if hasattr(self.store, "get_paper_summary_by_sha256"):
            existing = self.store.get_paper_summary_by_sha256(paper.sha256)
            if existing is not None and not force:
                return IngestResult(
                    paper_id=int(existing["id"]),
                    title=str(existing["title"]),
                    source=str(existing["source"]),
                    pdf_path=Path(existing["pdf_path"]),
                    sha256=paper.sha256,
                    page_count=int(existing["page_count"] or 0),
                    section_count=int(existing["section_count"] or 0),
                    passage_count=int(existing["passage_count"] or 0),
                    skipped=True,
                    reason="Already stored locally with matching SHA-256",
                )
        else:
            existing_id = self.store.get_paper_id_by_sha256(paper.sha256)
            if existing_id is not None and not force:
                return IngestResult(
                    paper_id=existing_id,
                    title=paper.title,
                    source=paper.source,
                    pdf_path=paper.pdf_path,
                    sha256=paper.sha256,
                    page_count=0,
                    section_count=0,
                    passage_count=0,
                    skipped=True,
                    reason="Already stored locally with matching SHA-256",
                )

        paper, extracted, chunks, embed_inputs = self._extract_chunk_and_build_inputs(paper)
        embeddings = self.embedder.embed_passages(embed_inputs) if embed_inputs else []
        try:
            paper_id = self.store.upsert_paper_with_passages(
                paper,
                extracted,
                chunks,
                embeddings,
                owner_user_id=owner_user_id,
                visibility=visibility,
                processing_status="processed",
                file_size_bytes=file_size_bytes,
            )
        except TypeError:
            paper_id = self.store.upsert_paper_with_passages(paper, extracted, chunks, embeddings)

        return IngestResult(
            paper_id=paper_id,
            title=paper.title,
            source=paper.source,
            pdf_path=paper.pdf_path,
            sha256=paper.sha256,
            page_count=extracted.page_count,
            section_count=len(extracted.sections),
            passage_count=len(chunks),
            skipped=False,
        )

    def ingest_papers(
        self, papers: Iterable[PaperMetadata], *, force: bool = False
    ) -> list[IngestResult]:
        """Ensure schema and process a batch of prepared papers."""
        self.store.ensure_schema()
        return [self.process_paper(paper, force=force) for paper in papers]

    def ingest_arxiv(
        self,
        *,
        query: str | None = None,
        arxiv_ids: list[str] | None = None,
        max_results: int = 5,
        force: bool = False,
        overwrite_pdf: bool = False,
    ) -> list[IngestResult]:
        """Fetch papers from arXiv, store PDFs locally, and ingest into pgvector."""
        papers = fetch_arxiv_papers(
            self.settings.papers_dir,
            query=query,
            arxiv_ids=arxiv_ids,
            max_results=max_results,
            timeout=self.settings.http_timeout_seconds,
            overwrite=overwrite_pdf,
        )
        return self.ingest_papers(papers, force=force)

    def ingest_openalex(
        self,
        *,
        query: str | None = None,
        work_ids: list[str] | None = None,
        max_results: int = 5,
        force: bool = False,
        overwrite_pdf: bool = False,
    ) -> list[IngestResult]:
        """Fetch open-access papers from OpenAlex, store PDFs locally, and ingest into pgvector."""
        papers = fetch_openalex_papers(
            self.settings.papers_dir,
            query=query,
            work_ids=work_ids,
            max_results=max_results,
            email=self.settings.openalex_email,
            api_key=self.settings.openalex_api_key,
            timeout=self.settings.http_timeout_seconds,
            overwrite=overwrite_pdf,
        )
        return self.ingest_papers(papers, force=force)

    def ingest_local_pdf(
        self,
        pdf_path: Path,
        *,
        source: PaperSource = "university_library",
        title: str | None = None,
        copy_to_store: bool = True,
        force: bool = False,
    ) -> IngestResult:
        """Ingest a single university library or local PDF file."""
        override: dict[str, Any] = {}
        if title:
            override["title"] = title
            override["title_overridden"] = True
        paper = ingest_local_pdf(
            pdf_path,
            self.settings.papers_dir,
            source_name=source,
            metadata_override=override or None,
            copy_to_store=copy_to_store,
        )
        self.store.ensure_schema()
        return self.process_paper(paper, force=force)

    def ingest_library_dir(
        self,
        library_dir: Path | None = None,
        *,
        source: PaperSource = "university_library",
        copy_to_store: bool = True,
        force: bool = False,
    ) -> list[IngestResult]:
        """Ingest all PDFs found in the local university library inbox directory."""
        target_dir = library_dir or self.settings.library_inbox_dir
        papers = scan_local_library(
            target_dir,
            self.settings.papers_dir,
            source_name=source,
            copy_to_store=copy_to_store,
        )
        return self.ingest_papers(papers, force=force)

    def ingest_library_dir_fast(
        self,
        library_dir: Path | None = None,
        *,
        source: PaperSource = "university_library",
        copy_to_store: bool = False,
        force: bool = False,
        max_workers: int = 6,
        batch_papers: int = 24,
    ) -> dict[str, int]:
        """Parallel extract/chunk + batched BGE embedding for large local libraries (500+ PDFs)."""
        self.store.ensure_schema()
        target_dir = library_dir or self.settings.library_inbox_dir
        papers = scan_local_library(
            target_dir,
            self.settings.papers_dir,
            source_name=source,
            copy_to_store=copy_to_store,
        )

        existing_map = {} if force else self.store.get_sha256_to_paper_id_map()
        pending: list[PaperMetadata] = []
        seen_batch_sha: set[str] = set()
        skipped = 0
        for p in papers:
            sha = p.sha256 or ""
            if (sha and sha in existing_map) or (sha and sha in seen_batch_sha):
                skipped += 1
                continue
            if sha:
                seen_batch_sha.add(sha)
            pending.append(p)

        processed = 0
        failed = 0
        for start in range(0, len(pending), batch_papers):
            sub_batch = pending[start : start + batch_papers]
            prepared: list[tuple[PaperMetadata, ExtractedDocument, list[PassageChunk], list[str]]] = []

            def _prep(item: PaperMetadata):
                return self._extract_chunk_and_build_inputs(item)

            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futures = {pool.submit(_prep, item): item for item in sub_batch}
                for fut, orig in futures.items():
                    try:
                        prepared.append(fut.result())
                    except Exception as exc:
                        failed += 1
                        logger.warning("Failed extracting %s: %s", orig.pdf_path, exc)

            if not prepared:
                continue

            flat_texts: list[str] = []
            spans: list[tuple[int, int]] = []
            for _, _, _, inputs in prepared:
                s_idx = len(flat_texts)
                flat_texts.extend(inputs)
                spans.append((s_idx, len(flat_texts)))

            flat_vectors = self.embedder.embed_passages(flat_texts) if flat_texts else []
            for (paper, extracted, chunks, _), (s_idx, e_idx) in zip(prepared, spans, strict=True):
                try:
                    self.store.upsert_paper_with_passages(
                        paper,
                        extracted,
                        chunks,
                        flat_vectors[s_idx:e_idx],
                    )
                    processed += 1
                except Exception as exc:
                    failed += 1
                    logger.warning("Failed storing %s: %s", paper.title, exc)

            logger.info(
                "Library ingestion progress: %d processed, %d skipped, %d failed (of %d)",
                processed,
                skipped,
                failed,
                len(papers),
            )

        return {
            "total_library": len(papers),
            "processed": processed,
            "skipped": skipped,
            "failed": failed,
        }

    def reindex_all(self) -> list[IngestResult]:
        """Re-extract, re-chunk, and re-embed all papers already stored locally."""
        self.store.ensure_schema()
        rows = self.store.list_papers_for_reindex()
        results: list[IngestResult] = []
        for row in rows:
            pdf_path = Path(row["pdf_path"])
            if not pdf_path.is_file():
                continue
            extra = dict(row.get("extra_metadata") or {})
            extra.pop("pdf_metadata", None)
            paper = PaperMetadata(
                source=row["source"],
                source_id=row.get("source_id"),
                doi=row.get("doi"),
                arxiv_id=row.get("arxiv_id"),
                openalex_id=row.get("openalex_id"),
                title=row["title"],
                authors=list(row.get("authors") or []),
                abstract=row.get("abstract"),
                venue=row.get("venue"),
                published_year=row.get("published_year"),
                published_date=row.get("published_date"),
                source_url=row.get("source_url"),
                pdf_path=pdf_path,
                sha256=row["sha256"],
                extra_metadata=extra,
            )
            results.append(self.process_paper(paper, force=True))
        return results
