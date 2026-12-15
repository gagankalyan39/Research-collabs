"""Stage 4: Embedding service (384-d local BGE-small or OpenAI-compatible LM Studio)."""

from research_pipeline.embedding.bge_embedder import (
    BgeSmallEmbedder,
    OpenAICompatibleEmbedder,
    build_embedder,
)

__all__ = ["BgeSmallEmbedder", "OpenAICompatibleEmbedder", "build_embedder"]

