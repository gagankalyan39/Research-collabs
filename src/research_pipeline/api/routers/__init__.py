"""Modular FastAPI routers for Chanakya Research Commons."""

from research_pipeline.api.routers.commons import router as commons_router
from research_pipeline.api.routers.documents import router as documents_router
from research_pipeline.api.routers.mining_and_analytics import router as mining_analytics_router
from research_pipeline.api.routers.social_and_messaging import router as social_messaging_router

__all__ = [
    "commons_router",
    "documents_router",
    "mining_analytics_router",
    "social_messaging_router",
]
