"""Bulk data collection (scholarly APIs, local library PDFs, RSS feeds, synthetic commons)."""

from research_pipeline.collection.departments import CHANAKYA_DEPARTMENTS, DEPT_BY_CODE, DepartmentSpec
from research_pipeline.collection.lakehouse import write_table_jsonl_and_parquet
from research_pipeline.collection.rss_feeds import CURATED_RSS_FEEDS, collect_rss_feeds
from research_pipeline.collection.runner import run_full_collection
from research_pipeline.collection.scholarly import collect_scholarly_library
from research_pipeline.collection.synthetic_commons import generate_synthetic_commons

__all__ = [
    "CHANAKYA_DEPARTMENTS",
    "CURATED_RSS_FEEDS",
    "DEPT_BY_CODE",
    "DepartmentSpec",
    "collect_rss_feeds",
    "collect_scholarly_library",
    "generate_synthetic_commons",
    "run_full_collection",
    "write_table_jsonl_and_parquet",
]
