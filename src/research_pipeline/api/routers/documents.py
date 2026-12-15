"""FastAPI routes for PDF upload, access-controlled library, page/file viewer, sharing & ingest."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse

from research_pipeline.api.deps import get_commons_repo, resolve_user
from research_pipeline.api.schemas import (
    ArxivIngestRequest,
    IngestResultOut,
    OpenAlexIngestRequest,
    ShareDocumentRequest,
)
from research_pipeline.models import IngestResult, PaperSource
from research_pipeline.sources.base import compute_sha256, is_valid_pdf_bytes, sanitize_filename
from research_pipeline.sources.local_library import ingest_local_pdf

router = APIRouter(tags=["documents"])


def _serialize_ingest(res: IngestResult) -> IngestResultOut:
    data = asdict(res)
    data["pdf_path"] = str(res.pdf_path.as_posix())
    return IngestResultOut(**data)


def _upload_pdf_impl(
    *,
    request: Request,
    raw: bytes,
    filename: str,
    title: str | None,
    authors: str,
    year: int | None,
    doi: str | None,
    source: PaperSource,
    url: str | None,
    visibility: str,
    force: bool,
) -> IngestResultOut:
    cfg = request.app.state.settings
    ingest_pipe = request.app.state.ingest_pipeline
    repo = get_commons_repo(request)
    _, user = resolve_user(request, required=False)
    owner_user_id = str(user["id"]) if user else None

    max_bytes = cfg.max_upload_mb * 1024 * 1024
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Please upload a `.pdf` file.")
    if len(raw) > max_bytes:
        raise HTTPException(status_code=413, detail=f"PDF exceeds {cfg.max_upload_mb} MB upload limit.")
    if not is_valid_pdf_bytes(raw):
        raise HTTPException(status_code=400, detail="Uploaded file does not have a valid PDF header.")

    clean_vis = visibility if visibility in {"private", "shared", "public"} else "private"
    if owner_user_id is None:
        clean_vis = "public"

    cfg.ensure_directories()
    safe_stem = sanitize_filename(Path(filename).stem, max_length=72)
    upload_subdir = cfg.papers_dir / "local"
    upload_subdir.mkdir(parents=True, exist_ok=True)
    stored_raw_path = upload_subdir / f"{safe_stem}.pdf"
    stored_raw_path.write_bytes(raw)
    sha = compute_sha256(stored_raw_path)

    override: dict[str, Any] = {}
    if title and title.strip():
        override["title"] = title.strip()
        override["title_overridden"] = True
    parsed_authors = [a.strip() for a in authors.split(",") if a.strip()]
    if parsed_authors:
        override["authors"] = parsed_authors
    if year is not None:
        override["published_year"] = year
    if doi and doi.strip():
        override["doi"] = doi.strip()
    if url and url.strip():
        override["source_url"] = url.strip()

    try:
        paper_meta = ingest_local_pdf(
            stored_raw_path,
            cfg.papers_dir,
            source_name=source,
            metadata_override=override or None,
            copy_to_store=True,
        )
        ingest_pipe.store.ensure_schema()
        result = ingest_pipe.process_paper(
            paper_meta,
            force=force,
            owner_user_id=owner_user_id,
            visibility=clean_vis,
            file_size_bytes=len(raw),
        )
        return _serialize_ingest(result)
    except Exception as exc:
        try:
            repo.record_failed_document(
                sha256=sha,
                title=(title or Path(filename).stem),
                pdf_path=stored_raw_path,
                owner_user_id=owner_user_id,
                visibility=clean_vis,
                error_message=str(exc),
                file_size_bytes=len(raw),
            )
        except Exception:
            pass
        raise HTTPException(status_code=400, detail=f"PDF processing failed: {exc}") from exc


@router.post("/documents/upload", response_model=IngestResultOut)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    authors: str = Form(default=""),
    year: int | None = Form(default=None),
    doi: str | None = Form(default=None),
    source: PaperSource = Form(default="local"),
    visibility: str = Form(default="private"),
    url: str | None = Form(default=None),
    force: bool = Form(default=False),
) -> IngestResultOut:
    """Upload a personal or shared academic PDF and run PyMuPDF + OCR + chunking + pgvector indexing."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing upload filename.")
    raw = await file.read()
    return _upload_pdf_impl(
        request=request,
        raw=raw,
        filename=file.filename,
        title=title,
        authors=authors,
        year=year,
        doi=doi,
        source=source,
        url=url,
        visibility=visibility,
        force=force,
    )


@router.post("/documents/upload-pdf", response_model=IngestResultOut)
async def upload_pdf_legacy(
    request: Request,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    authors: str = Form(default=""),
    year: int | None = Form(default=None),
    doi: str | None = Form(default=None),
    source: PaperSource = Form(default="university_library"),
    visibility: str = Form(default="public"),
    url: str | None = Form(default=None),
    force: bool = Form(default=False),
) -> IngestResultOut:
    """Backward-compatible PDF upload endpoint supporting private/shared/public visibility."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing upload filename.")
    raw = await file.read()
    return _upload_pdf_impl(
        request=request,
        raw=raw,
        filename=file.filename,
        title=title,
        authors=authors,
        year=year,
        doi=doi,
        source=source,
        url=url,
        visibility=visibility,
        force=force,
    )


@router.get("/documents")
def list_documents(
    request: Request,
    q: str | None = Query(default=None),
    scope: str = Query(default="all"),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[dict[str, Any]]:
    """List documents authorized for the current user (public library + owned private + shared)."""
    _, user = resolve_user(request, required=False)
    uid = str(user["id"]) if user else None
    repo = get_commons_repo(request)
    return repo.list_documents_scoped(user_id=uid, query=q, scope=scope, limit=limit, offset=offset)


@router.get("/papers")
def list_papers(request: Request, limit: int = 200) -> list[dict[str, Any]]:
    """Access-scoped paper listing (preserves existing `/papers` route contract)."""
    _, user = resolve_user(request, required=False)
    uid = str(user["id"]) if user else None
    store = request.app.state.ingest_pipeline.store
    capped = max(1, min(limit, 2000))
    try:
        return store.list_papers(limit=capped, authorized_user_id=uid)
    except TypeError:
        return store.list_papers(limit=capped)


@router.get("/documents/{document_id}")
def get_document(request: Request, document_id: int) -> dict[str, Any]:
    """Fetch document metadata, sections, and page index after enforcing ACL."""
    _, user = resolve_user(request, required=False)
    uid = str(user["id"]) if user else None
    try:
        doc = get_commons_repo(request).get_document_detail(document_id, user_id=uid)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not doc:
        raise HTTPException(status_code=404, detail=f"Document #{document_id} not found.")
    return doc


@router.get("/documents/{document_id}/status")
def get_document_status(request: Request, document_id: int) -> dict[str, Any]:
    """Return document processing status, page count, passage count, OCR pages, and any errors."""
    _, user = resolve_user(request, required=False)
    uid = str(user["id"]) if user else None
    try:
        doc = get_commons_repo(request).get_document_detail(document_id, user_id=uid)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not doc:
        raise HTTPException(status_code=404, detail=f"Document #{document_id} not found.")
    return {
        "document_id": doc["id"],
        "title": doc["title"],
        "processing_status": doc.get("processing_status") or "processed",
        "processing_error": doc.get("processing_error"),
        "page_count": doc.get("page_count") or 0,
        "passage_count": doc.get("passage_count") or 0,
        "ocr_pages": doc.get("ocr_pages") or [],
        "visibility": doc.get("visibility") or "public",
    }


@router.get("/documents/{document_id}/pages/{page_number}")
def get_document_page(request: Request, document_id: int, page_number: int) -> dict[str, Any]:
    """Fetch extracted text and OCR flag for a single page of an authorized document."""
    _, user = resolve_user(request, required=False)
    uid = str(user["id"]) if user else None
    try:
        page = get_commons_repo(request).get_document_page_text(document_id, page_number, user_id=uid)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not page:
        raise HTTPException(status_code=404, detail=f"Page {page_number} of document #{document_id} not found.")
    return page


@router.get("/documents/{document_id}/file")
def stream_document_pdf(request: Request, document_id: int) -> FileResponse:
    """Stream the underlying PDF file inline for authorized users only."""
    _, user = resolve_user(request, required=False)
    uid = str(user["id"]) if user else None
    try:
        doc = get_commons_repo(request).get_document_detail(document_id, user_id=uid)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not doc:
        raise HTTPException(status_code=404, detail=f"Document #{document_id} not found.")
    pdf_path = Path(str(doc["pdf_path"]))
    if not pdf_path.is_file():
        raise HTTPException(status_code=404, detail="Stored PDF file not found on disk.")
    return FileResponse(
        pdf_path,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{pdf_path.name}"'},
    )


@router.post("/documents/{document_id}/share")
def share_document(request: Request, document_id: int, body: ShareDocumentRequest) -> dict[str, Any]:
    """Grant explicit read/write access on a private/shared document to another university user."""
    _, user = resolve_user(request, required=True)
    assert user is not None
    try:
        return get_commons_repo(request).share_document(
            document_id,
            owner_user_id=str(user["id"]),
            target_email=body.email,
            access_level=body.access_level,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.delete("/documents/{document_id}")
@router.delete("/papers/{document_id}")
def delete_document(request: Request, document_id: int) -> dict[str, Any]:
    """Delete an owned or unassigned paper after verifying access control."""
    _, user = resolve_user(request, required=False)
    uid = str(user["id"]) if user else None
    store = request.app.state.ingest_pipeline.store
    if hasattr(store, "user_can_access_document"):
        try:
            deleted = get_commons_repo(request).delete_document_scoped(document_id, user_id=uid)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
    else:
        deleted = store.delete_paper(document_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Document #{document_id} not found.")
    return {"status": "deleted", **deleted}


@router.post("/reindex", response_model=list[IngestResultOut])
def reindex_papers(request: Request) -> list[IngestResultOut]:
    """Re-extract, re-chunk, and re-embed all locally stored papers."""
    results = request.app.state.ingest_pipeline.reindex_all()
    return [_serialize_ingest(r) for r in results]


@router.post("/ingest/arxiv", response_model=list[IngestResultOut])
def ingest_arxiv(request: Request, body: ArxivIngestRequest) -> list[IngestResultOut]:
    """Download arXiv PDFs locally and ingest via Pipeline A."""
    try:
        results = request.app.state.ingest_pipeline.ingest_arxiv(
            query=body.query,
            arxiv_ids=body.arxiv_ids or None,
            max_results=body.max_results,
            force=body.force,
        )
        return [_serialize_ingest(r) for r in results]
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"arXiv ingestion failed: {exc}") from exc


@router.post("/ingest/openalex", response_model=list[IngestResultOut])
def ingest_openalex(request: Request, body: OpenAlexIngestRequest) -> list[IngestResultOut]:
    """Download OpenAlex open-access PDFs locally and ingest via Pipeline A."""
    try:
        results = request.app.state.ingest_pipeline.ingest_openalex(
            query=body.query,
            work_ids=body.work_ids or None,
            max_results=body.max_results,
            force=body.force,
        )
        return [_serialize_ingest(r) for r in results]
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"OpenAlex ingestion failed: {exc}") from exc
