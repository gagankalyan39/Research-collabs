"""Configuration settings for Chanakya Research Commons (Pipeline A + RAG + Feed)."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote_plus

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # PostgreSQL + pgvector
    postgres_host: str = "localhost"
    postgres_port: int = 5434
    postgres_db: str = "research_knowledge"
    postgres_user: str = "postgres"
    postgres_password: str = "postgres"

    # Local storage paths
    data_dir: Path = Field(default=Path("data"))
    papers_dir: Path = Field(default=Path("data/papers"))
    library_inbox_dir: Path = Field(default=Path("data/library"))
    uploads_dir: Path = Field(default=Path("data/uploads"))
    max_upload_mb: int = Field(default=50, ge=1, le=250)

    # Chunking & Extraction
    chunk_size_tokens: int = Field(default=380, ge=50, le=500)
    chunk_overlap_tokens: int = Field(default=64, ge=0, le=250)
    min_chunk_tokens: int = Field(default=45, ge=1)
    ocr_enabled: bool = True

    # Embeddings (BGE-small produces 384-d vectors; supports local sentence-transformers or LM Studio /v1/embeddings)
    embedding_provider: str = "local"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dimension: int = 384
    embedding_batch_size: int = Field(default=32, ge=1)
    embedding_device: str = "auto"
    embedding_api_base_url: str = "http://127.0.0.1:1234/v1"
    embedding_api_key: str = "lm-studio"
    embedding_api_model: str = "text-embedding-bge-small-en-v1.5"

    # External paper APIs
    openalex_api_key: str | None = None
    openalex_email: str | None = None
    semantic_scholar_api_key: str | None = None
    external_search_timeout_seconds: float = Field(default=8.0, gt=0)
    external_search_cache_ttl_seconds: int = Field(default=900, ge=30)
    http_timeout_seconds: float = Field(default=45.0, gt=0)

    # Provider-Independent AI Service Layer (LM Studio + External API such as Gemini)
    llm_provider: str = "lm_studio"
    llm_fallback_to_gemini: bool = True

    # Local OpenAI-compatible model endpoint (LM Studio)
    lm_studio_base_url: str = "http://127.0.0.1:1234/v1"
    lm_studio_api_key: str = "lm-studio"
    lm_studio_model: str = "qwen3.5-4b"
    lm_studio_timeout_seconds: float = Field(default=120.0, gt=0)
    lm_studio_max_tokens: int = Field(default=1800, ge=128, le=16384)
    lm_studio_disable_thinking: bool = True

    # External Model API (Gemini)
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3-flash-preview"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_timeout_seconds: float = Field(default=120.0, gt=0)
    gemini_thinking_budget: int | None = 0

    # Retrieval & Conversational Memory
    full_doc_batch_tokens: int = Field(default=120000, ge=800, le=500000)
    default_top_k: int = Field(default=5, ge=1, le=20)
    max_top_k: int = Field(default=10, ge=1, le=25)
    chat_history_window: int = Field(default=8, ge=2, le=24)

    # Local PostgreSQL Authentication & University Profile Rules
    allowed_email_domain: str = "xyzuniversity.edu.in"
    session_ttl_days: int = Field(default=30, ge=1, le=365)
    auth_required: bool = False
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8501,http://127.0.0.1:8501"

    @property
    def allowed_origins(self) -> list[str]:
        """Parse comma-separated CORS origins."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def avatars_dir(self) -> Path:
        return self.uploads_dir / "avatars"

    @property
    def group_images_dir(self) -> Path:
        return self.uploads_dir / "group_images"

    @property
    def message_attachments_dir(self) -> Path:
        return self.uploads_dir / "attachments"

    @property
    def database_url(self) -> str:
        """Build a PostgreSQL connection URI with URL-escaped credentials."""
        user = quote_plus(self.postgres_user)
        password = quote_plus(self.postgres_password)
        return (
            f"postgresql://{user}:{password}@"
            f"{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    def ensure_directories(self) -> None:
        """Create local storage directories if they do not exist."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.papers_dir.mkdir(parents=True, exist_ok=True)
        self.library_inbox_dir.mkdir(parents=True, exist_ok=True)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.avatars_dir.mkdir(parents=True, exist_ok=True)
        self.group_images_dir.mkdir(parents=True, exist_ok=True)
        self.message_attachments_dir.mkdir(parents=True, exist_ok=True)
        for source_dir in ("arxiv", "openalex", "university_library", "local"):
            (self.papers_dir / source_dir).mkdir(parents=True, exist_ok=True)
