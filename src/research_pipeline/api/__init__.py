"""FastAPI backend exposing Pipeline A ingestion and Pipeline B RAG endpoints."""

from research_pipeline.api.main import app, create_app

__all__ = ["app", "create_app"]
