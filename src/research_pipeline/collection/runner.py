"""End-to-end orchestrator for DMW-CourseProject local data collection & ingestion."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import time
from typing import Any

from research_pipeline.collection.lakehouse import write_table_jsonl_and_parquet
from research_pipeline.collection.rss_feeds import CURATED_RSS_FEEDS, collect_rss_feeds, parse_feed_xml
from research_pipeline.collection.scholarly import collect_scholarly_library
from research_pipeline.collection.synthetic_commons import generate_synthetic_commons
from research_pipeline.config import Settings
from research_pipeline.pipeline import ResearchIngestionPipeline

logger = logging.getLogger(__name__)


def run_full_collection(
    settings: Settings | None = None,
    *,
    target_papers: int = 560,
    seed: int = 42,
    skip_ingest: bool = False,
) -> dict[str, Any]:
    """Collect 500+ library PDFs, RSS articles, citations, synthetic activity, Parquet/JSONL & DB."""
    cfg = settings or Settings()
    cfg.ensure_directories()
    raw_dir = cfg.data_dir / "raw"
    commons_dir = cfg.data_dir / "commons"
    raw_dir.mkdir(parents=True, exist_ok=True)
    commons_dir.mkdir(parents=True, exist_ok=True)

    logger.info("Step 1/4: Collecting >= %d scholarly PDFs into %s ...", target_papers, cfg.library_inbox_dir)
    scholarly_bundle = collect_scholarly_library(
        cfg.library_inbox_dir,
        raw_dir,
        target_count=target_papers,
        openalex_api_key=cfg.openalex_api_key,
        openalex_email=cfg.openalex_email,
        timeout=min(cfg.http_timeout_seconds, 35.0),
    )
    papers = scholarly_bundle["papers"]
    citation_edges = scholarly_bundle["citation_edges"]

    logger.info("Step 2/4: Collecting curated RSS/Atom articles into %s ...", raw_dir / "rss")
    rss_articles = collect_rss_feeds(raw_dir / "rss")

    logger.info("Step 3/4: Generating synthetic campus activity & planted ground truth ...")
    synthetic = generate_synthetic_commons(papers, rss_articles, seed=seed)

    # Persist ELT Bronze/Gold analytical files (JSONL + Parquet + ground_truth.json)
    tables_to_export: dict[str, list[dict[str, Any]]] = {
        "papers_catalog": papers,
        "paper_citations": citation_edges,
        "rss_articles": rss_articles,
        "university_members": synthetic["university_members"],
        "member_follows": synthetic["member_follows"],
        "library_saves": synthetic["library_saves"],
        "university_posts": synthetic["university_posts"],
        "university_comments": synthetic["university_comments"],
        "activity_events": synthetic["activity_events"],
        "external_catalog_with_duplicates": synthetic["external_catalog_with_duplicates"],
        "author_mentions": synthetic["author_mentions"],
    }
    exported_files: dict[str, dict[str, str]] = {}
    for tbl_name, rows in tables_to_export.items():
        jsonl_p, parquet_p = write_table_jsonl_and_parquet(rows, commons_dir, tbl_name)
        exported_files[tbl_name] = {
            "jsonl": str(jsonl_p.as_posix()),
            "parquet": str(parquet_p.as_posix()),
            "rows": len(rows),  # type: ignore[dict-item]
        }

    gt_path = commons_dir / "ground_truth.json"
    gt_path.write_text(json.dumps(synthetic["ground_truth"], ensure_ascii=False, indent=2), encoding="utf-8")

    ingest_summary: dict[str, int] = {"processed": 0, "skipped": 0, "failed": 0, "total_library": 0}
    db_counts: dict[str, Any] = {}

    if not skip_ingest:
        logger.info("Step 4/4: Extracting, embedding, and loading %d library PDFs + Commons tables into PostgreSQL ...", len(papers))
        pipeline = ResearchIngestionPipeline(cfg)
        pipeline.init_storage()
        ingest_summary = pipeline.ingest_library_dir_fast(
            cfg.library_inbox_dir,
            source="university_library",
            copy_to_store=False,
        )
        db_counts = pipeline.store.load_commons_datasets(
            {
                **synthetic,
                "rss_articles": rss_articles,
                "citation_edges": citation_edges,
            }
        )

    manifest = {
        "library_dir": str(cfg.library_inbox_dir.as_posix()),
        "raw_dir": str(raw_dir.as_posix()),
        "commons_dir": str(commons_dir.as_posix()),
        "ground_truth_file": str(gt_path.as_posix()),
        "scholarly_fetch": {
            "library_pdf_count": len(papers),
            "citation_edges_count": len(citation_edges),
            "internal_citation_edges": sum(1 for e in citation_edges if e["is_internal"]),
            "openalex_candidates": scholarly_bundle["openalex_candidates"],
            "arxiv_candidates": scholarly_bundle["arxiv_candidates"],
            "semantic_scholar": scholarly_bundle["semantic_scholar"],
        },
        "ground_truth_counts": synthetic["ground_truth"]["counts"],
        "exported_tables": exported_files,
        "ingest_summary": ingest_summary,
        "postgres_counts": db_counts,
    }
    (commons_dir / "collection_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return manifest


def run_incremental_refresh(
    settings: Settings | None = None,
    *,
    include_rss: bool = True,
    max_new_papers: int = 0,
    topics: list[str] | None = None,
) -> dict[str, Any]:
    """Perform an incremental external refresh without re-downloading or re-processing existing content."""
    import httpx
    from psycopg.types.json import Jsonb

    from research_pipeline.mining import (
        backfill_search_embeddings,
        build_and_store_dedup_and_entities,
        compute_and_store_pagerank,
        rebuild_cosave_matrix,
        refresh_trends_and_monitoring,
    )

    cfg = settings or Settings()
    cfg.ensure_directories()
    raw_rss_dir = cfg.data_dir / "raw" / "rss"
    raw_rss_dir.mkdir(parents=True, exist_ok=True)
    commons_dir = cfg.data_dir / "commons"
    commons_dir.mkdir(parents=True, exist_ok=True)

    pipeline = ResearchIngestionPipeline(cfg)
    pipeline.init_storage()
    errors: list[dict[str, str]] = []
    started_at = datetime.now(timezone.utc).isoformat()

    new_rss_articles: list[dict[str, Any]] = []
    skipped_rss = 0
    if include_rss:
        with pipeline.store._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT article_id, url FROM rss_articles")
                existing_ids = {str(r["article_id"]) for r in cur.fetchall()}
                cur.execute("SELECT url FROM rss_articles")
                existing_urls = {str(r["url"]) for r in cur.fetchall()}

        with httpx.Client(
            timeout=min(cfg.http_timeout_seconds, 20.0),
            follow_redirects=True,
            headers={"User-Agent": "ChanakyaResearchCommons/1.0 (incremental-rss)"},
        ) as client:
            for feed in CURATED_RSS_FEEDS:
                try:
                    resp = client.get(feed.url)
                    resp.raise_for_status()
                    (raw_rss_dir / f"{feed.feed_id}.xml").write_bytes(resp.content)
                    parsed = parse_feed_xml(resp.content, feed, max_items=40)
                    for art in parsed:
                        if art["article_id"] in existing_ids or art["url"] in existing_urls:
                            skipped_rss += 1
                            continue
                        existing_ids.add(art["article_id"])
                        existing_urls.add(art["url"])
                        new_rss_articles.append(art)
                except Exception as exc:
                    msg = f"RSS refresh error [{feed.feed_id}]: {exc}"
                    logger.warning(msg)
                    errors.append({"source": feed.feed_id, "error": str(exc)})

        if new_rss_articles:
            with pipeline.store._connect(with_vector=False) as conn:
                with conn.cursor() as cur:
                    cur.executemany(
                        """
                        INSERT INTO rss_articles (
                            article_id, feed_id, feed_name, category, department,
                            title, url, summary, published_at, tags
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (article_id) DO NOTHING
                        """,
                        [
                            (
                                a["article_id"],
                                a["feed_id"],
                                a["feed_name"],
                                a["category"],
                                a.get("department"),
                                a["title"],
                                a["url"],
                                a.get("summary"),
                                a.get("published_at"),
                                Jsonb(a.get("tags") or []),
                            )
                            for a in new_rss_articles
                        ],
                    )
                conn.commit()

            with pipeline.store._connect(with_vector=False) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT article_id, feed_id, feed_name, category, department, title, url, summary, published_at, tags FROM rss_articles"
                    )
                    all_rss = [dict(r) for r in cur.fetchall()]
            write_table_jsonl_and_parquet(all_rss, commons_dir, "rss_articles")

    new_papers_stored = 0
    skipped_papers = 0
    if max_new_papers > 0:
        query_topics = topics or ["retrieval augmented generation", "graph neural networks", "differential privacy"]
        for topic in query_topics:
            if new_papers_stored >= max_new_papers:
                break
            per_batch = max(1, min(5, max_new_papers - new_papers_stored))
            try:
                for res in pipeline.ingest_arxiv(query=topic, max_results=per_batch, force=False):
                    if res.skipped:
                        skipped_papers += 1
                    else:
                        new_papers_stored += 1
            except Exception as exc:
                logger.warning("Incremental arXiv refresh error (%s): %s", topic, exc)
                errors.append({"source": f"arxiv:{topic}", "error": str(exc)})

    emb_stats = backfill_search_embeddings(pipeline.store, pipeline.embedder, max_per_table=500)
    dedup_stats = build_and_store_dedup_and_entities(pipeline.store)
    graph_stats = compute_and_store_pagerank(pipeline.store)
    cosave_stats = rebuild_cosave_matrix(pipeline.store)
    trend_stats = refresh_trends_and_monitoring(pipeline.store)

    manifest_path = commons_dir / "collection_manifest.json"
    manifest_data: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest_data = {}

    refresh_entry = {
        "started_at": started_at,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "new_rss_articles": len(new_rss_articles),
        "skipped_rss_duplicates": skipped_rss,
        "new_papers_ingested": new_papers_stored,
        "skipped_existing_papers": skipped_papers,
        "errors": errors,
        "embeddings_backfilled": emb_stats,
        "dedup_and_entities": dedup_stats,
        "citation_graph": graph_stats,
        "cosave_pairs": cosave_stats.get("association_edges", 0),
        "spike_episodes": len(trend_stats.get("spike_episodes") or []),
    }
    history = list(manifest_data.get("incremental_refreshes") or [])
    history.append(refresh_entry)
    manifest_data["incremental_refreshes"] = history[-25:]
    manifest_data["last_incremental_refresh"] = refresh_entry
    manifest_path.write_text(json.dumps(manifest_data, ensure_ascii=False, indent=2), encoding="utf-8")
    return refresh_entry


def run_scheduled_refresh_loop(
    settings: Settings | None = None,
    *,
    interval_minutes: int = 360,
    max_new_papers: int = 2,
    max_runs: int | None = None,
) -> list[dict[str, Any]]:
    """Run incremental external refresh on a recurring schedule (cron alternative inside container/host)."""
    runs: list[dict[str, Any]] = []
    idx = 0
    while max_runs is None or idx < max_runs:
        idx += 1
        try:
            res = run_incremental_refresh(settings, include_rss=True, max_new_papers=max_new_papers)
            runs.append(res)
            logger.info(
                "Scheduled refresh #%d complete: %d new RSS, %d new papers, %d errors",
                idx,
                res["new_rss_articles"],
                res["new_papers_ingested"],
                len(res["errors"]),
            )
        except Exception as exc:
            logger.exception("Scheduled refresh #%d failed: %s", idx, exc)
            runs.append({"error": str(exc)})
        if max_runs is not None and idx >= max_runs:
            break
        time.sleep(max(1, interval_minutes) * 60)
    return runs
