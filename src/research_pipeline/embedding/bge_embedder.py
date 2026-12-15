"""Configurable 384-d embedding service (local BGE-small or OpenAI-compatible LM Studio)."""

from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Sequence

import httpx
import torch
from sentence_transformers import SentenceTransformer

if TYPE_CHECKING:
    from research_pipeline.config import Settings

logger = logging.getLogger(__name__)

BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "


def resolve_device(requested: str = "auto") -> str:
    """Resolve compute device (`cuda`, `mps`, or `cpu`) for sentence-transformers."""
    if requested != "auto":
        return requested
    if torch.cuda.is_available():
        return "cuda"
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 1e-12:
        return vec
    return [v / norm for v in vec]


class BgeSmallEmbedder:
    """Lazy-loading wrapper around `BAAI/bge-small-en-v1.5` (384 dimensions)."""

    def __init__(
        self,
        model_name: str = "BAAI/bge-small-en-v1.5",
        *,
        expected_dim: int = 384,
        batch_size: int = 32,
        device: str = "auto",
    ) -> None:
        self.model_name = model_name
        self.expected_dim = expected_dim
        self.batch_size = batch_size
        self.device = resolve_device(device)
        self._model: SentenceTransformer | None = None

    @property
    def model(self) -> SentenceTransformer:
        """Load the embedding model on first use."""
        if self._model is None:
            logger.info("Loading embedding model %s on %s", self.model_name, self.device)
            loaded = SentenceTransformer(self.model_name, device=self.device)
            dim = (
                loaded.get_embedding_dimension()
                if hasattr(loaded, "get_embedding_dimension")
                else loaded.get_sentence_embedding_dimension()
            )
            if dim != self.expected_dim:
                raise ValueError(
                    f"Model {self.model_name} produced {dim}-d vectors, expected {self.expected_dim}."
                )
            self._model = loaded
        return self._model

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        """Encode passage strings into normalized 384-dimensional float vectors."""
        if not texts:
            return []
        vectors = self.model.encode(
            list(texts),
            batch_size=self.batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
            convert_to_numpy=True,
        )
        if vectors.ndim != 2 or vectors.shape[1] != self.expected_dim:
            raise ValueError(
                f"Unexpected embedding matrix shape {vectors.shape}; expected (*, {self.expected_dim})."
            )
        return vectors.tolist()

    def embed_query(self, question: str) -> list[float]:
        """Encode a search question using BGE's recommended retrieval prefix."""
        cleaned = question.strip()
        if not cleaned:
            raise ValueError("Question must not be empty.")
        return self.embed_passages([f"{BGE_QUERY_INSTRUCTION}{cleaned}"])[0]


class OpenAICompatibleEmbedder:
    """Calls LM Studio / OpenAI-compatible `/v1/embeddings` with optional local fallback."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:1234/v1",
        api_key: str = "lm-studio",
        model_name: str = "text-embedding-bge-small-en-v1.5",
        expected_dim: int = 384,
        batch_size: int = 32,
        fallback: BgeSmallEmbedder | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model_name = model_name
        self.expected_dim = expected_dim
        self.batch_size = batch_size
        self.fallback = fallback

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        out: list[list[float]] = []
        items = list(texts)
        try:
            for idx in range(0, len(items), self.batch_size):
                batch = items[idx : idx + self.batch_size]
                resp = httpx.post(
                    f"{self.base_url}/embeddings",
                    headers=headers,
                    json={"model": self.model_name, "input": batch},
                    timeout=60.0,
                )
                resp.raise_for_status()
                data = sorted(resp.json().get("data") or [], key=lambda row: row.get("index", 0))
                if len(data) != len(batch):
                    raise ValueError("Embedding API returned mismatched vector count.")
                for row in data:
                    vec = [float(x) for x in row["embedding"]]
                    if len(vec) != self.expected_dim:
                        raise ValueError(
                            f"Embedding API returned {len(vec)}-d vector, expected {self.expected_dim}."
                        )
                    out.append(_l2_normalize(vec))
            return out
        except Exception as exc:
            if self.fallback is not None:
                logger.warning("Remote embedding endpoint failed (%s); falling back to local BGE-small.", exc)
                return self.fallback.embed_passages(items)
            raise

    def embed_query(self, question: str) -> list[float]:
        cleaned = question.strip()
        if not cleaned:
            raise ValueError("Question must not be empty.")
        return self.embed_passages([f"{BGE_QUERY_INSTRUCTION}{cleaned}"])[0]


def build_embedder(settings: Settings) -> BgeSmallEmbedder | OpenAICompatibleEmbedder:
    """Factory selecting local sentence-transformers or LM Studio OpenAI-compatible embeddings."""
    local_embedder = BgeSmallEmbedder(
        model_name=settings.embedding_model,
        expected_dim=settings.embedding_dimension,
        batch_size=settings.embedding_batch_size,
        device=settings.embedding_device,
    )
    if (settings.embedding_provider or "local").strip().lower() in {"lm_studio", "openai_compatible", "api"}:
        return OpenAICompatibleEmbedder(
            base_url=settings.embedding_api_base_url,
            api_key=settings.embedding_api_key,
            model_name=settings.embedding_api_model,
            expected_dim=settings.embedding_dimension,
            batch_size=settings.embedding_batch_size,
            fallback=local_embedder,
        )
    return local_embedder
