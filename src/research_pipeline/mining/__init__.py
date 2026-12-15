"""Data mining modules for Chanakya Research Commons: dedup, PageRank, unified search, recs, trends."""

from research_pipeline.mining.citation_graph import compute_and_store_pagerank, compute_citation_pagerank
from research_pipeline.mining.dedup_and_entities import (
    build_and_store_dedup_and_entities,
    deduplicate_catalog_records,
    resolve_author_entities,
)
from research_pipeline.mining.recommendations import (
    compute_cosave_associations,
    get_also_saved_papers,
    rebuild_cosave_matrix,
    recommend_papers_for_user,
)
from research_pipeline.mining.trends_and_monitoring import (
    detect_spam_accounts_and_posts,
    detect_topic_spikes_from_events,
    list_monitoring_alerts,
    refresh_trends_and_monitoring,
    review_monitoring_alert,
)
from research_pipeline.mining.unified_search import UnifiedSearchService, backfill_search_embeddings

__all__ = [
    "UnifiedSearchService",
    "backfill_search_embeddings",
    "build_and_store_dedup_and_entities",
    "compute_and_store_pagerank",
    "compute_citation_pagerank",
    "compute_cosave_associations",
    "deduplicate_catalog_records",
    "detect_spam_accounts_and_posts",
    "detect_topic_spikes_from_events",
    "get_also_saved_papers",
    "list_monitoring_alerts",
    "rebuild_cosave_matrix",
    "recommend_papers_for_user",
    "refresh_trends_and_monitoring",
    "resolve_author_entities",
    "review_monitoring_alert",
]
