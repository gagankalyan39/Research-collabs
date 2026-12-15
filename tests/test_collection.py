"""Tests for Chanakya Research Commons collection, RSS parsing, Parquet export, and synthetic data."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd

from research_pipeline.collection.lakehouse import write_table_jsonl_and_parquet
from research_pipeline.collection.rss_feeds import CuratedFeed, parse_feed_xml
from research_pipeline.collection.scholarly import _build_citation_edges
from research_pipeline.collection.synthetic_commons import generate_synthetic_commons


def test_parse_rss_and_atom_feeds() -> None:
    rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Test Feed</title>
      <item>
        <title>Vector Indexing Survey</title>
        <link>https://example.org/post-1</link>
        <description>&lt;p&gt;Practical guide to HNSW.&lt;/p&gt;</description>
        <category>databases</category>
        <pubDate>Tue, 10 Nov 2026 10:00:00 GMT</pubDate>
      </item>
    </channel></rss>"""
    feed = CuratedFeed("test_rss", "Test Feed", "https://example.org/rss", "DMW", "technical_blog")
    items = parse_feed_xml(rss_xml, feed)
    assert len(items) == 1
    assert items[0]["title"] == "Vector Indexing Survey"
    assert items[0]["summary"] == "Practical guide to HNSW."
    assert items[0]["tags"] == ["databases"]

    atom_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <title>RAG Evaluation</title>
        <link href="https://example.org/atom-1" />
        <summary>Evaluating citations in RAG.</summary>
        <updated>2026-11-12T12:00:00Z</updated>
      </entry>
    </feed>"""
    atom_items = parse_feed_xml(atom_xml, feed)
    assert len(atom_items) == 1
    assert atom_items[0]["url"] == "https://example.org/atom-1"


def test_synthetic_commons_meets_sheet_thresholds_and_parquet(tmp_path) -> None:
    sample_papers = [
        {
            "sha256": f"sha_{i:04d}",
            "openalex_id": f"W{1000 + i}",
            "arxiv_id": f"2501.{1000 + i:05d}",
            "doi": f"10.1000/test.{i}",
            "title": f"Scalable Method {i}: Graph and Vector Analysis in Engineering",
            "authors": [f"Aarav Sharma{i}", f"Priya Nair{i}"],
            "abstract": f"Abstract discussing method {i} across empirical evaluations.",
            "department": ("CSE", "DMW", "CYB", "ROB", "ECE", "BIO", "PHY", "ECO")[i % 8],
            "original_source": "openalex" if i % 2 == 0 else "arxiv",
            "published_year": 2024 + (i % 2),
            "referenced_works": [f"W{1000 + max(0, i - 1)}", "W999999"] if i > 0 else [],
        }
        for i in range(60)
    ]
    sample_rss = [
        {"article_id": f"rss_{i}", "title": f"News {i}", "url": f"https://news.example/{i}"}
        for i in range(10)
    ]

    citations = _build_citation_edges(sample_papers)
    assert any(c["is_internal"] for c in citations)
    assert any(not c["is_internal"] for c in citations)

    commons = generate_synthetic_commons(sample_papers, sample_rss, seed=42)
    gt = commons["ground_truth"]
    counts = gt["counts"]
    assert counts["departments"] >= 6
    assert counts["members"] >= 50
    assert counts["posts_and_comments_total"] >= 2000
    assert counts["activity_events"] >= 10000
    assert counts["follows"] > 200
    assert counts["planted_duplicate_pairs"] == 30
    assert counts["planted_author_variant_groups"] >= 30
    assert counts["spam_accounts"] == 4
    assert counts["planted_topic_spikes"] == 4

    # Verify activity spans at least 6 months (~180+ days)
    event_times = [datetime.fromisoformat(e["created_at"]) for e in commons["activity_events"]]
    assert (max(event_times) - min(event_times)) >= timedelta(days=180)

    # Verify member table contains no synthetic-only spam label columns
    for member in commons["university_members"]:
        assert "is_spam" not in member
        assert "is_synthetic" not in member

    # Verify Parquet + JSONL round-trip
    jsonl_p, parquet_p = write_table_jsonl_and_parquet(commons["university_members"], tmp_path, "members")
    assert jsonl_p.is_file() and parquet_p.is_file()
    df = pd.read_parquet(parquet_p)
    assert len(df) == counts["members"]


def test_clean_pg_value_strips_nul_bytes() -> None:
    from research_pipeline.storage.postgres_store import _clean_pg_value

    dirty = {"title": "Robust\x00 SLAM", "authors": ["A\x00B"], "nested": {"k\x00": "v\x00"}}
    cleaned = _clean_pg_value(dirty)
    assert cleaned == {"title": "Robust SLAM", "authors": ["AB"], "nested": {"k": "v"}}
