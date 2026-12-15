"""Curated RSS/Atom news and technical blog collector (raw XML preserved)."""

from __future__ import annotations

import hashlib
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class CuratedFeed:
    """Open research blog, university news, or preprint RSS/Atom feed."""

    feed_id: str
    feed_name: str
    url: str
    department: str
    category: str


CURATED_RSS_FEEDS: tuple[CuratedFeed, ...] = (
    CuratedFeed("mit_news_ai", "MIT News — AI", "https://news.mit.edu/rss/topic/artificial-intelligence2", "CSE", "university_news"),
    CuratedFeed("mit_news_research", "MIT News — Research", "https://news.mit.edu/rss/research", "PHY", "university_news"),
    CuratedFeed("bair_blog", "Berkeley BAIR Blog", "https://bair.berkeley.edu/blog/feed.xml", "CSE", "technical_blog"),
    CuratedFeed("google_research", "Google Research Blog", "https://research.google/blog/rss/", "CSE", "technical_blog"),
    CuratedFeed("huggingface_blog", "Hugging Face Blog", "https://huggingface.co/blog/feed.xml", "DMW", "technical_blog"),
    CuratedFeed("nature_news", "Nature Research News", "https://www.nature.com/nature.rss", "BIO", "research_news"),
    CuratedFeed("arxiv_cs_ai", "arXiv cs.AI Daily", "https://export.arxiv.org/rss/cs.AI", "CSE", "preprint_feed"),
    CuratedFeed("arxiv_cs_lg", "arXiv cs.LG Daily", "https://export.arxiv.org/rss/cs.LG", "DMW", "preprint_feed"),
    CuratedFeed("arxiv_cs_db", "arXiv cs.DB Daily", "https://export.arxiv.org/rss/cs.DB", "DMW", "preprint_feed"),
    CuratedFeed("arxiv_cs_cr", "arXiv cs.CR Daily", "https://export.arxiv.org/rss/cs.CR", "CYB", "preprint_feed"),
    CuratedFeed("arxiv_cs_ro", "arXiv cs.RO Daily", "https://export.arxiv.org/rss/cs.RO", "ROB", "preprint_feed"),
)


def _strip_html(text: str | None) -> str:
    if not text:
        return ""
    cleaned = _TAG_RE.sub(" ", text)
    return _WS_RE.sub(" ", cleaned).strip()


def _local_name(tag: str) -> str:
    return tag.split("}", maxsplit=1)[-1].lower()


def _find_child_text(elem: ET.Element, *names: str) -> str:
    wanted = set(names)
    for child in elem:
        if _local_name(child.tag) in wanted:
            if _local_name(child.tag) == "link" and child.attrib.get("href"):
                return str(child.attrib["href"]).strip()
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _find_tags(elem: ET.Element) -> list[str]:
    tags: list[str] = []
    for child in elem:
        if _local_name(child.tag) == "category":
            val = child.attrib.get("term") or child.attrib.get("label") or (child.text or "")
            cleaned = _WS_RE.sub(" ", val).strip()
            if cleaned and cleaned not in tags:
                tags.append(cleaned)
    return tags[:8]


def parse_feed_xml(xml_bytes: bytes, feed: CuratedFeed, *, max_items: int = 80) -> list[dict[str, Any]]:
    """Parse RSS 2.0, RSS 1.0 (RDF), or Atom XML bytes into clean article records."""
    root = ET.fromstring(xml_bytes)
    entries: list[ET.Element] = []
    for elem in root.iter():
        if _local_name(elem.tag) in {"item", "entry"}:
            entries.append(elem)

    articles: list[dict[str, Any]] = []
    for elem in entries[:max_items]:
        title = _strip_html(_find_child_text(elem, "title"))
        link = _find_child_text(elem, "link", "id")
        if not title or not link:
            continue
        summary = _strip_html(_find_child_text(elem, "description", "summary", "content"))
        if len(summary) > 1600:
            summary = summary[:1597].rstrip() + "..."
        published = _find_child_text(elem, "pubdate", "published", "updated", "date")
        tags = _find_tags(elem) or [feed.department.lower(), feed.category]
        digest = hashlib.sha256(f"{feed.feed_id}|{link}".encode("utf-8")).hexdigest()[:16]
        articles.append(
            {
                "article_id": f"{feed.feed_id}:{digest}",
                "feed_id": feed.feed_id,
                "feed_name": feed.feed_name,
                "category": feed.category,
                "department": feed.department,
                "title": title,
                "url": link,
                "summary": summary or title,
                "published_at": published or None,
                "tags": tags,
            }
        )
    return articles


def collect_rss_feeds(
    raw_rss_dir: Path,
    *,
    feeds: tuple[CuratedFeed, ...] = CURATED_RSS_FEEDS,
    max_per_feed: int = 60,
    timeout: float = 20.0,
) -> list[dict[str, Any]]:
    """Fetch curated open RSS/Atom feeds, save raw XML unchanged, and return parsed articles."""
    raw_rss_dir.mkdir(parents=True, exist_ok=True)
    all_articles: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    with httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": "ChanakyaResearchCommons/1.0 (rss-collector)"},
    ) as client:
        for feed in feeds:
            try:
                resp = client.get(feed.url)
                resp.raise_for_status()
                raw_path = raw_rss_dir / f"{feed.feed_id}.xml"
                raw_path.write_bytes(resp.content)
                parsed = parse_feed_xml(resp.content, feed, max_items=max_per_feed)
                for art in parsed:
                    if art["url"] not in seen_urls:
                        seen_urls.add(art["url"])
                        all_articles.append(art)
                logger.info("Collected %d articles from RSS feed %s", len(parsed), feed.feed_id)
            except Exception as exc:
                logger.warning("RSS feed %s failed (%s); skipping cleanly.", feed.feed_id, exc)

    return all_articles
