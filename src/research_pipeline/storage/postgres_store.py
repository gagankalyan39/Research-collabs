"""PostgreSQL + pgvector storage repository for Pipeline A."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Sequence

import psycopg
from pgvector import Vector
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from research_pipeline.db.seed_interests import (
    ensure_default_recommendation_settings,
    sanitize_commons_feed,
    seed_interests,
    sync_commons_sequences,
)
from research_pipeline.models import ExtractedDocument, PaperMetadata, PassageChunk

_SCHEMA_SQL = """
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS papers (
    id BIGSERIAL PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL CHECK (source IN ('openalex', 'arxiv', 'university_library', 'local')),
    source_id TEXT,
    doi TEXT,
    arxiv_id TEXT,
    openalex_id TEXT,
    title TEXT NOT NULL,
    authors JSONB NOT NULL DEFAULT '[]'::jsonb,
    abstract TEXT,
    venue TEXT,
    published_year INTEGER,
    published_date TEXT,
    page_count INTEGER NOT NULL DEFAULT 0,
    sections JSONB NOT NULL DEFAULT '[]'::jsonb,
    pdf_path TEXT NOT NULL,
    source_url TEXT,
    extra_metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS passages (
    id BIGSERIAL PRIMARY KEY,
    paper_id BIGINT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    section_title TEXT,
    page_start INTEGER NOT NULL,
    page_end INTEGER NOT NULL,
    char_start INTEGER NOT NULL,
    char_end INTEGER NOT NULL,
    token_count INTEGER NOT NULL,
    text TEXT NOT NULL,
    embedding vector(__EMBEDDING_DIM__) NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (paper_id, chunk_index)
);

CREATE INDEX IF NOT EXISTS idx_papers_source ON papers(source);
CREATE INDEX IF NOT EXISTS idx_papers_doi ON papers(doi) WHERE doi IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_papers_arxiv_id ON papers(arxiv_id) WHERE arxiv_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_papers_openalex_id ON papers(openalex_id) WHERE openalex_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_papers_title ON papers USING gin (to_tsvector('english', title));

CREATE INDEX IF NOT EXISTS idx_passages_paper_id ON passages(paper_id);
CREATE INDEX IF NOT EXISTS idx_passages_section ON passages(section_title);
CREATE INDEX IF NOT EXISTS idx_passages_embedding_hnsw
    ON passages USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS idx_passages_text_fts
    ON passages USING gin (to_tsvector('english', text));

CREATE TABLE IF NOT EXISTS chats (
    id BIGSERIAL PRIMARY KEY,
    user_id TEXT,
    title TEXT NOT NULL DEFAULT 'New chat',
    paper_id BIGINT REFERENCES papers(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE chats ADD COLUMN IF NOT EXISTS user_id TEXT;
CREATE INDEX IF NOT EXISTS idx_chats_user_id ON chats(user_id);

CREATE TABLE IF NOT EXISTS user_profiles (
    user_id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT,
    full_name TEXT NOT NULL,
    university_id TEXT,
    role TEXT NOT NULL DEFAULT 'student',
    department TEXT,
    batch_year INTEGER,
    bio TEXT,
    interests JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS password_hash TEXT;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS onboarding_completed BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE papers ADD COLUMN IF NOT EXISTS owner_user_id TEXT;
ALTER TABLE papers ADD COLUMN IF NOT EXISTS visibility TEXT NOT NULL DEFAULT 'public';
ALTER TABLE papers ADD COLUMN IF NOT EXISTS processing_status TEXT NOT NULL DEFAULT 'processed';
ALTER TABLE papers ADD COLUMN IF NOT EXISTS processing_error TEXT;
ALTER TABLE papers ADD COLUMN IF NOT EXISTS file_size_bytes BIGINT;
ALTER TABLE papers ADD COLUMN IF NOT EXISTS ocr_pages JSONB NOT NULL DEFAULT '[]'::jsonb;
CREATE INDEX IF NOT EXISTS idx_papers_owner_visibility ON papers(owner_user_id, visibility);

CREATE TABLE IF NOT EXISTS user_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_user_sessions_user_id ON user_sessions(user_id);

CREATE TABLE IF NOT EXISTS chat_messages (
    id BIGSERIAL PRIMARY KEY,
    chat_id BIGINT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    intent TEXT,
    model TEXT,
    caption TEXT,
    sources JSONB NOT NULL DEFAULT '[]'::jsonb,
    verified_citations JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS intent TEXT;

CREATE INDEX IF NOT EXISTS idx_chat_messages_chat_id ON chat_messages(chat_id, id);

-- Chanakya Research Commons: citation graph, external catalog, RSS feeds & activity tables
CREATE TABLE IF NOT EXISTS paper_citations (
    id BIGSERIAL PRIMARY KEY,
    citing_openalex_id TEXT NOT NULL,
    cited_openalex_id TEXT NOT NULL,
    citing_paper_id BIGINT REFERENCES papers(id) ON DELETE CASCADE,
    cited_paper_id BIGINT REFERENCES papers(id) ON DELETE SET NULL,
    is_internal BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (citing_openalex_id, cited_openalex_id)
);
CREATE INDEX IF NOT EXISTS idx_paper_citations_internal ON paper_citations(is_internal);

CREATE TABLE IF NOT EXISTS external_catalog_records (
    record_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    canonical_uid TEXT,
    title TEXT NOT NULL,
    authors JSONB NOT NULL DEFAULT '[]'::jsonb,
    abstract TEXT,
    doi TEXT,
    arxiv_id TEXT,
    openalex_id TEXT,
    department TEXT,
    published_year INTEGER
);
CREATE INDEX IF NOT EXISTS idx_external_catalog_dept ON external_catalog_records(department);

CREATE TABLE IF NOT EXISTS rss_articles (
    article_id TEXT PRIMARY KEY,
    feed_id TEXT NOT NULL,
    feed_name TEXT NOT NULL,
    category TEXT NOT NULL,
    department TEXT,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    summary TEXT,
    published_at TEXT,
    tags JSONB NOT NULL DEFAULT '[]'::jsonb
);

CREATE TABLE IF NOT EXISTS university_members (
    id INTEGER PRIMARY KEY,
    member_key TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL CHECK (role IN ('student', 'faculty', 'researcher', 'admin')),
    department TEXT NOT NULL,
    interests JSONB NOT NULL DEFAULT '[]'::jsonb,
    bio TEXT,
    joined_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS member_follows (
    follower_id INTEGER NOT NULL REFERENCES university_members(id) ON DELETE CASCADE,
    followee_id INTEGER NOT NULL REFERENCES university_members(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (follower_id, followee_id)
);

CREATE TABLE IF NOT EXISTS library_saves (
    id INTEGER PRIMARY KEY,
    member_id INTEGER NOT NULL REFERENCES university_members(id) ON DELETE CASCADE,
    paper_id BIGINT REFERENCES papers(id) ON DELETE CASCADE,
    paper_sha256 TEXT NOT NULL,
    collection_name TEXT NOT NULL,
    private_note TEXT,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_library_saves_paper ON library_saves(paper_id);

CREATE TABLE IF NOT EXISTS university_posts (
    id INTEGER PRIMARY KEY,
    author_id INTEGER NOT NULL REFERENCES university_members(id) ON DELETE CASCADE,
    department TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    tags JSONB NOT NULL DEFAULT '[]'::jsonb,
    paper_id BIGINT REFERENCES papers(id) ON DELETE SET NULL,
    paper_sha256 TEXT,
    upvotes INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_university_posts_dept ON university_posts(department);

CREATE TABLE IF NOT EXISTS university_comments (
    id INTEGER PRIMARY KEY,
    post_id INTEGER NOT NULL REFERENCES university_posts(id) ON DELETE CASCADE,
    author_id INTEGER NOT NULL REFERENCES university_members(id) ON DELETE CASCADE,
    parent_comment_id INTEGER,
    body TEXT NOT NULL,
    upvotes INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS activity_events (
    id INTEGER PRIMARY KEY,
    member_id INTEGER NOT NULL REFERENCES university_members(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL CHECK (event_type IN ('save', 'view', 'search')),
    paper_id BIGINT REFERENCES papers(id) ON DELETE SET NULL,
    paper_sha256 TEXT,
    query_text TEXT,
    topic TEXT,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_activity_events_type_time ON activity_events(event_type, created_at);

CREATE TABLE IF NOT EXISTS author_mentions (
    id INTEGER PRIMARY KEY,
    paper_id BIGINT REFERENCES papers(id) ON DELETE CASCADE,
    paper_sha256 TEXT NOT NULL,
    observed_name TEXT NOT NULL,
    source TEXT NOT NULL,
    variant_group TEXT NOT NULL
);

-- Chanakya Research Commons platform extensions: interests, feed, interactions, doc access & pages
ALTER TABLE university_members ADD COLUMN IF NOT EXISTS user_id TEXT;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_university_members_user_id') THEN
    ALTER TABLE university_members ADD CONSTRAINT uq_university_members_user_id UNIQUE (user_id);
  END IF;
END $$;

ALTER TABLE university_posts ADD COLUMN IF NOT EXISTS share_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE university_posts ADD COLUMN IF NOT EXISTS is_deleted BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE university_posts ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

CREATE TABLE IF NOT EXISTS interests (
    id SERIAL PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL UNIQUE,
    description TEXT,
    keywords JSONB NOT NULL DEFAULT '[]'::jsonb,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_interests (
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    interest_id INTEGER NOT NULL REFERENCES interests(id) ON DELETE CASCADE,
    weight FLOAT NOT NULL DEFAULT 2.0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, interest_id)
);
CREATE INDEX IF NOT EXISTS idx_user_interests_user ON user_interests(user_id);

CREATE TABLE IF NOT EXISTS post_interests (
    post_id INTEGER NOT NULL REFERENCES university_posts(id) ON DELETE CASCADE,
    interest_id INTEGER NOT NULL REFERENCES interests(id) ON DELETE CASCADE,
    relevance FLOAT NOT NULL DEFAULT 1.0,
    PRIMARY KEY (post_id, interest_id)
);
CREATE INDEX IF NOT EXISTS idx_post_interests_interest ON post_interests(interest_id);

CREATE TABLE IF NOT EXISTS post_votes (
    id BIGSERIAL PRIMARY KEY,
    post_id INTEGER NOT NULL REFERENCES university_posts(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (post_id, user_id)
);

CREATE TABLE IF NOT EXISTS saved_posts (
    id BIGSERIAL PRIMARY KEY,
    post_id INTEGER NOT NULL REFERENCES university_posts(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (post_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_saved_posts_user ON saved_posts(user_id);

CREATE TABLE IF NOT EXISTS post_views (
    id BIGSERIAL PRIMARY KEY,
    post_id INTEGER NOT NULL REFERENCES university_posts(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    dwell_seconds INTEGER NOT NULL DEFAULT 0,
    meaningful_read BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (post_id, user_id)
);

CREATE TABLE IF NOT EXISTS hidden_posts (
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    post_id INTEGER NOT NULL REFERENCES university_posts(id) ON DELETE CASCADE,
    reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, post_id)
);

CREATE TABLE IF NOT EXISTS post_reports (
    id BIGSERIAL PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    post_id INTEGER NOT NULL REFERENCES university_posts(id) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    details TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, post_id)
);

CREATE TABLE IF NOT EXISTS user_activity (
    id BIGSERIAL PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    action_type TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    weight FLOAT NOT NULL DEFAULT 0.0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_user_activity_user_time ON user_activity(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS user_interest_scores (
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    interest_id INTEGER NOT NULL REFERENCES interests(id) ON DELETE CASCADE,
    explicit_score FLOAT NOT NULL DEFAULT 0.0,
    behavioral_score FLOAT NOT NULL DEFAULT 0.0,
    total_score FLOAT NOT NULL DEFAULT 0.0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, interest_id)
);

CREATE TABLE IF NOT EXISTS feed_impressions (
    id BIGSERIAL PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    post_id INTEGER NOT NULL REFERENCES university_posts(id) ON DELETE CASCADE,
    feed_section TEXT NOT NULL,
    rank_position INTEGER NOT NULL DEFAULT 0,
    score FLOAT NOT NULL DEFAULT 0.0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_feed_impressions_user_post ON feed_impressions(user_id, post_id, created_at DESC);

CREATE TABLE IF NOT EXISTS recommendation_settings (
    id SERIAL PRIMARY KEY,
    user_id TEXT UNIQUE REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    weight_onboarding_interest FLOAT NOT NULL DEFAULT 2.0,
    weight_view FLOAT NOT NULL DEFAULT 1.0,
    weight_meaningful_read FLOAT NOT NULL DEFAULT 2.0,
    weight_upvote FLOAT NOT NULL DEFAULT 4.0,
    weight_save FLOAT NOT NULL DEFAULT 5.0,
    weight_comment FLOAT NOT NULL DEFAULT 3.0,
    weight_share FLOAT NOT NULL DEFAULT 4.0,
    weight_follow FLOAT NOT NULL DEFAULT 3.0,
    weight_hide FLOAT NOT NULL DEFAULT -5.0,
    weight_report FLOAT NOT NULL DEFAULT -8.0,
    alpha_explicit FLOAT NOT NULL DEFAULT 0.28,
    alpha_behavioral FLOAT NOT NULL DEFAULT 0.24,
    alpha_topic_similarity FLOAT NOT NULL DEFAULT 0.14,
    alpha_popularity FLOAT NOT NULL DEFAULT 0.12,
    alpha_freshness FLOAT NOT NULL DEFAULT 0.12,
    alpha_following FLOAT NOT NULL DEFAULT 0.10,
    alpha_diversity_penalty FLOAT NOT NULL DEFAULT 0.12,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS document_access (
    id BIGSERIAL PRIMARY KEY,
    paper_id BIGINT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    access_level TEXT NOT NULL CHECK (access_level IN ('owner', 'read', 'write')),
    granted_by TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (paper_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_document_access_user ON document_access(user_id);

CREATE TABLE IF NOT EXISTS document_pages (
    id BIGSERIAL PRIMARY KEY,
    paper_id BIGINT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    char_count INTEGER NOT NULL DEFAULT 0,
    is_scanned BOOLEAN NOT NULL DEFAULT FALSE,
    ocr_applied BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (paper_id, page_number)
);
CREATE INDEX IF NOT EXISTS idx_document_pages_paper ON document_pages(paper_id, page_number);

-- Migration 0002 additions kept idempotent for clean fresh boots
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS homepage_url TEXT;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS publications_url TEXT;
ALTER TABLE university_members ADD COLUMN IF NOT EXISTS homepage_url TEXT;
ALTER TABLE university_members ADD COLUMN IF NOT EXISTS publications_url TEXT;
ALTER TABLE university_members ADD COLUMN IF NOT EXISTS spam_review_status TEXT NOT NULL DEFAULT 'clear';
ALTER TABLE university_posts ADD COLUMN IF NOT EXISTS link_url TEXT;

CREATE TABLE IF NOT EXISTS user_followed_topics (
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    topic TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, topic)
);
CREATE INDEX IF NOT EXISTS idx_user_followed_topics_user ON user_followed_topics(user_id);

CREATE TABLE IF NOT EXISTS university_library_items (
    id BIGSERIAL PRIMARY KEY,
    canonical_key TEXT NOT NULL UNIQUE,
    item_type TEXT NOT NULL CHECK (item_type IN ('paper', 'article', 'url', 'doi', 'arxiv')),
    paper_id BIGINT REFERENCES papers(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    authors JSONB NOT NULL DEFAULT '[]'::jsonb,
    abstract TEXT,
    source TEXT NOT NULL DEFAULT 'university_library',
    source_url TEXT,
    doi TEXT,
    arxiv_id TEXT,
    openalex_id TEXT,
    department TEXT,
    published_year INTEGER,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by_user_id TEXT REFERENCES user_profiles(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_univ_lib_paper_id ON university_library_items(paper_id);

CREATE TABLE IF NOT EXISTS library_collections (
    id SERIAL PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, name)
);
CREATE INDEX IF NOT EXISTS idx_library_collections_user ON library_collections(user_id);

CREATE TABLE IF NOT EXISTS user_saved_items (
    id BIGSERIAL PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    library_item_id BIGINT NOT NULL REFERENCES university_library_items(id) ON DELETE CASCADE,
    member_id INTEGER REFERENCES university_members(id) ON DELETE SET NULL,
    private_notes TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, library_item_id)
);
CREATE INDEX IF NOT EXISTS idx_user_saved_items_user ON user_saved_items(user_id);
CREATE INDEX IF NOT EXISTS idx_user_saved_items_item ON user_saved_items(library_item_id);

CREATE TABLE IF NOT EXISTS collection_items (
    collection_id INTEGER NOT NULL REFERENCES library_collections(id) ON DELETE CASCADE,
    saved_item_id BIGINT NOT NULL REFERENCES user_saved_items(id) ON DELETE CASCADE,
    added_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (collection_id, saved_item_id)
);

ALTER TABLE external_catalog_records ADD COLUMN IF NOT EXISTS embedding vector(__EMBEDDING_DIM__);
ALTER TABLE rss_articles ADD COLUMN IF NOT EXISTS embedding vector(__EMBEDDING_DIM__);
ALTER TABLE university_posts ADD COLUMN IF NOT EXISTS embedding vector(__EMBEDDING_DIM__);

CREATE INDEX IF NOT EXISTS idx_ext_catalog_fts
    ON external_catalog_records USING gin (to_tsvector('english', COALESCE(title, '') || ' ' || COALESCE(abstract, '')));
CREATE INDEX IF NOT EXISTS idx_rss_articles_fts
    ON rss_articles USING gin (to_tsvector('english', COALESCE(title, '') || ' ' || COALESCE(summary, '')));
CREATE INDEX IF NOT EXISTS idx_posts_fts
    ON university_posts USING gin (to_tsvector('english', COALESCE(title, '') || ' ' || COALESCE(body, '')));

CREATE TABLE IF NOT EXISTS dedup_clusters (
    cluster_id TEXT PRIMARY KEY,
    canonical_title TEXT NOT NULL,
    canonical_doi TEXT,
    canonical_arxiv_id TEXT,
    canonical_openalex_id TEXT,
    canonical_paper_id BIGINT REFERENCES papers(id) ON DELETE SET NULL,
    sources JSONB NOT NULL DEFAULT '[]'::jsonb,
    member_record_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    match_reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
    similarity_score FLOAT NOT NULL DEFAULT 1.0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS dedup_record_links (
    record_id TEXT PRIMARY KEY,
    cluster_id TEXT NOT NULL REFERENCES dedup_clusters(cluster_id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    match_method TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS author_entities (
    entity_id TEXT PRIMARY KEY,
    canonical_name TEXT NOT NULL,
    normalized_key TEXT NOT NULL,
    variant_names JSONB NOT NULL DEFAULT '[]'::jsonb,
    departments JSONB NOT NULL DEFAULT '[]'::jsonb,
    paper_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    mention_count INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS paper_graph_metrics (
    paper_key TEXT PRIMARY KEY,
    paper_id BIGINT REFERENCES papers(id) ON DELETE CASCADE,
    openalex_id TEXT,
    pagerank FLOAT NOT NULL DEFAULT 0.0,
    in_degree INTEGER NOT NULL DEFAULT 0,
    out_degree INTEGER NOT NULL DEFAULT 0,
    computed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_search_history (
    id BIGSERIAL PRIMARY KEY,
    user_id TEXT REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    query TEXT NOT NULL,
    filters JSONB NOT NULL DEFAULT '{}'::jsonb,
    result_counts JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS paper_cosave_associations (
    source_paper_id BIGINT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    target_paper_id BIGINT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    support FLOAT NOT NULL DEFAULT 0.0,
    confidence FLOAT NOT NULL DEFAULT 0.0,
    lift FLOAT NOT NULL DEFAULT 1.0,
    jaccard_cf FLOAT NOT NULL DEFAULT 0.0,
    co_count INTEGER NOT NULL DEFAULT 0,
    method TEXT NOT NULL DEFAULT 'fp_growth+item_cf',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (source_paper_id, target_paper_id)
);

CREATE TABLE IF NOT EXISTS trend_snapshots (
    id BIGSERIAL PRIMARY KEY,
    window_days INTEGER NOT NULL,
    topic TEXT NOT NULL,
    department TEXT NOT NULL DEFAULT 'ALL',
    current_count INTEGER NOT NULL DEFAULT 0,
    baseline_mean FLOAT NOT NULL DEFAULT 0.0,
    baseline_std FLOAT NOT NULL DEFAULT 0.0,
    z_score FLOAT NOT NULL DEFAULT 0.0,
    growth_ratio FLOAT NOT NULL DEFAULT 1.0,
    is_spike BOOLEAN NOT NULL DEFAULT FALSE,
    computed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS monitoring_alerts (
    id BIGSERIAL PRIMARY KEY,
    alert_key TEXT NOT NULL UNIQUE,
    alert_type TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('low', 'medium', 'high')),
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    title TEXT NOT NULL,
    reason TEXT NOT NULL,
    evidence JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'reviewed_confirmed', 'dismissed')),
    reviewed_by_user_id TEXT REFERENCES user_profiles(user_id) ON DELETE SET NULL,
    reviewed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""

_FTS_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does",
    "explain", "for", "from", "give", "how", "in", "is", "it", "me", "of",
    "on", "or", "paper", "papers", "report", "say", "summarize", "summary",
    "tell", "that", "the", "this", "to", "what", "when", "where", "which",
    "who", "why", "with",
}


def _clean_pg_value(value: Any) -> Any:
    """Recursively strip NUL (0x00) bytes disallowed in PostgreSQL TEXT and JSONB."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_clean_pg_value(item) for item in value]
    if isinstance(value, dict):
        return {str(k).replace("\x00", ""): _clean_pg_value(v) for k, v in value.items()}
    return value


def _build_or_search_query(query_text: str | None) -> str | None:
    """Extract clean alphanumeric search terms joined with OR for websearch_to_tsquery."""
    if not query_text:
        return None
    terms: list[str] = []
    seen: set[str] = set()
    for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]{1,}", query_text):
        lowered = token.lower()
        if lowered in _FTS_STOPWORDS or lowered in seen:
            continue
        seen.add(lowered)
        terms.append(token)
        if len(terms) >= 12:
            break
    return " OR ".join(terms) if terms else None


class PostgresVectorStore:
    """Manages local PostgreSQL + pgvector storage for papers and embedded passages."""

    def __init__(self, database_url: str, *, embedding_dim: int = 384) -> None:
        self.database_url = database_url
        self.embedding_dim = embedding_dim

    def _connect(self, *, with_vector: bool = True) -> psycopg.Connection[Any]:
        conn = psycopg.connect(self.database_url, row_factory=dict_row)
        if with_vector:
            register_vector(conn)
        return conn

    def ensure_schema(self) -> None:
        """Create pgvector extension, tables, indexes, and idempotent seed rows."""
        ddl = _SCHEMA_SQL.replace("__EMBEDDING_DIM__", str(int(self.embedding_dim)))
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(ddl)
                slug_to_id = seed_interests(cur)
                ensure_default_recommendation_settings(cur)
                sync_commons_sequences(cur)
                sanitize_commons_feed(cur, slug_to_id)
            conn.commit()
        from research_pipeline.storage.social_store import SocialRepository

        SocialRepository(self).ensure_schema()

    def get_sha256_to_paper_id_map(self) -> dict[str, int]:
        """Return mapping of stored `sha256 -> papers.id` in one query."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, sha256 FROM papers")
                return {str(row["sha256"]): int(row["id"]) for row in cur.fetchall()}

    def load_commons_datasets(self, datasets: dict[str, Any]) -> dict[str, int]:
        """Atomically populate Chanakya Research Commons tables in PostgreSQL."""
        self.ensure_schema()
        sha_to_id = self.get_sha256_to_paper_id_map()

        members = datasets.get("university_members") or []
        follows = datasets.get("member_follows") or []
        saves = datasets.get("library_saves") or []
        posts = datasets.get("university_posts") or []
        comments = datasets.get("university_comments") or []
        events = datasets.get("activity_events") or []
        ext_catalog = datasets.get("external_catalog_with_duplicates") or []
        rss = datasets.get("rss_articles") or []
        citations = datasets.get("citation_edges") or []
        author_mentions = datasets.get("author_mentions") or []

        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    TRUNCATE TABLE
                        activity_events,
                        university_comments,
                        university_posts,
                        library_saves,
                        member_follows,
                        author_mentions,
                        paper_citations,
                        external_catalog_records,
                        rss_articles,
                        university_members
                    RESTART IDENTITY CASCADE
                    """
                )

                if members:
                    cur.executemany(
                        """
                        INSERT INTO university_members (
                            id, member_key, name, email, role, department, interests, bio, joined_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        [
                            (
                                int(m["id"]),
                                m["member_key"],
                                m["name"],
                                m["email"],
                                m["role"],
                                m["department"],
                                Jsonb(m.get("interests") or []),
                                m.get("bio"),
                                m["joined_at"],
                            )
                            for m in members
                        ],
                    )

                if follows:
                    cur.executemany(
                        """
                        INSERT INTO member_follows (follower_id, followee_id, created_at)
                        VALUES (%s, %s, %s)
                        ON CONFLICT DO NOTHING
                        """,
                        [(int(f["follower_id"]), int(f["followee_id"]), f["created_at"]) for f in follows],
                    )

                if saves:
                    cur.executemany(
                        """
                        INSERT INTO library_saves (
                            id, member_id, paper_id, paper_sha256, collection_name, private_note, created_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        [
                            (
                                int(s["id"]),
                                int(s["member_id"]),
                                sha_to_id.get(str(s["paper_sha256"])),
                                s["paper_sha256"],
                                s["collection_name"],
                                s.get("private_note"),
                                s["created_at"],
                            )
                            for s in saves
                        ],
                    )

                if posts:
                    cur.executemany(
                        """
                        INSERT INTO university_posts (
                            id, author_id, department, title, body, tags, paper_id, paper_sha256, upvotes, created_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        [
                            (
                                int(p["id"]),
                                int(p["author_id"]),
                                p["department"],
                                p["title"],
                                p["body"],
                                Jsonb(p.get("tags") or []),
                                sha_to_id.get(str(p.get("paper_sha256") or "")),
                                p.get("paper_sha256"),
                                int(p.get("upvotes") or 0),
                                p["created_at"],
                            )
                            for p in posts
                        ],
                    )

                if comments:
                    cur.executemany(
                        """
                        INSERT INTO university_comments (
                            id, post_id, author_id, parent_comment_id, body, upvotes, created_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        [
                            (
                                int(c["id"]),
                                int(c["post_id"]),
                                int(c["author_id"]),
                                c.get("parent_comment_id"),
                                c["body"],
                                int(c.get("upvotes") or 0),
                                c["created_at"],
                            )
                            for c in comments
                        ],
                    )

                if events:
                    cur.executemany(
                        """
                        INSERT INTO activity_events (
                            id, member_id, event_type, paper_id, paper_sha256, query_text, topic, created_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        [
                            (
                                int(e["id"]),
                                int(e["member_id"]),
                                e["event_type"],
                                sha_to_id.get(str(e.get("paper_sha256") or "")),
                                e.get("paper_sha256"),
                                e.get("query_text"),
                                e.get("topic"),
                                e["created_at"],
                            )
                            for e in events
                        ],
                    )

                if ext_catalog:
                    cur.executemany(
                        """
                        INSERT INTO external_catalog_records (
                            record_id, source, canonical_uid, title, authors, abstract,
                            doi, arxiv_id, openalex_id, department, published_year
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (record_id) DO NOTHING
                        """,
                        [
                            (
                                r["record_id"],
                                r["source"],
                                r.get("canonical_uid"),
                                r["title"],
                                Jsonb(r.get("authors") or []),
                                r.get("abstract"),
                                r.get("doi"),
                                r.get("arxiv_id"),
                                r.get("openalex_id"),
                                r.get("department"),
                                r.get("published_year"),
                            )
                            for r in ext_catalog
                        ],
                    )

                if rss:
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
                            for a in rss
                        ],
                    )

                if citations:
                    cur.executemany(
                        """
                        INSERT INTO paper_citations (
                            citing_openalex_id, cited_openalex_id, citing_paper_id, cited_paper_id, is_internal
                        ) VALUES (%s, %s, %s, %s, %s)
                        ON CONFLICT (citing_openalex_id, cited_openalex_id) DO NOTHING
                        """,
                        [
                            (
                                c["citing_openalex_id"],
                                c["cited_openalex_id"],
                                sha_to_id.get(str(c.get("citing_sha256") or "")),
                                sha_to_id.get(str(c.get("cited_sha256") or "")),
                                bool(c.get("is_internal")),
                            )
                            for c in citations
                        ],
                    )

                if author_mentions:
                    cur.executemany(
                        """
                        INSERT INTO author_mentions (
                            id, paper_id, paper_sha256, observed_name, source, variant_group
                        ) VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        [
                            (
                                int(m["id"]),
                                sha_to_id.get(str(m.get("paper_sha256") or "")),
                                m["paper_sha256"],
                                m["observed_name"],
                                m["source"],
                                m["variant_group"],
                            )
                            for m in author_mentions
                        ],
                    )
            conn.commit()
        return self.get_commons_stats()

    def get_commons_stats(self) -> dict[str, Any]:
        """Return PostgreSQL row counts across library and Chanakya Commons tables."""
        tables = (
            "papers",
            "passages",
            "paper_citations",
            "external_catalog_records",
            "rss_articles",
            "university_members",
            "member_follows",
            "library_saves",
            "university_posts",
            "university_comments",
            "activity_events",
            "author_mentions",
        )
        counts: dict[str, int] = {}
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                for tbl in tables:
                    cur.execute(f"SELECT COUNT(*) AS cnt FROM {tbl}")
                    counts[tbl] = int(cur.fetchone()["cnt"])
                cur.execute("SELECT COUNT(*) AS cnt FROM paper_citations WHERE is_internal = TRUE")
                counts["internal_paper_citations"] = int(cur.fetchone()["cnt"])
                cur.execute(
                    """
                    SELECT event_type, COUNT(*) AS cnt
                    FROM activity_events
                    GROUP BY event_type
                    ORDER BY event_type
                    """
                )
                counts["events_by_type"] = {row["event_type"]: int(row["cnt"]) for row in cur.fetchall()}  # type: ignore[assignment]
        return counts

    def get_paper_id_by_sha256(self, sha256: str) -> int | None:
        """Return the stored paper ID if a PDF with this SHA-256 already exists."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM papers WHERE sha256 = %s", (sha256,))
                row = cur.fetchone()
                return int(row["id"]) if row else None

    def get_paper_summary_by_sha256(self, sha256: str) -> dict[str, Any] | None:
        """Return stored paper summary including existing passage count for duplicate PDFs."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        p.id,
                        p.source,
                        p.title,
                        p.page_count,
                        p.pdf_path,
                        jsonb_array_length(p.sections) AS section_count,
                        COUNT(ps.id) AS passage_count
                    FROM papers p
                    LEFT JOIN passages ps ON ps.paper_id = p.id
                    WHERE p.sha256 = %s
                    GROUP BY p.id
                    """,
                    (sha256,),
                )
                row = cur.fetchone()
                return dict(row) if row else None

    def delete_paper(self, paper_id: int) -> dict[str, Any] | None:
        """Delete a paper and all its passages by ID, returning the deleted row summary."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM papers WHERE id = %s RETURNING id, title, source, pdf_path",
                    (paper_id,),
                )
                row = cur.fetchone()
            conn.commit()
            return dict(row) if row else None

    def list_papers_for_reindex(self) -> list[dict[str, Any]]:
        """Return all stored papers with metadata needed to re-extract and re-embed."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        id, sha256, source, source_id, doi, arxiv_id, openalex_id,
                        title, authors, abstract, venue, published_year, published_date,
                        pdf_path, source_url, extra_metadata
                    FROM papers
                    ORDER BY id ASC
                    """
                )
                return list(cur.fetchall())

    def upsert_paper_with_passages(
        self,
        paper: PaperMetadata,
        extracted: ExtractedDocument,
        passages: Sequence[PassageChunk],
        embeddings: Sequence[Sequence[float]],
        *,
        owner_user_id: str | None = None,
        visibility: str = "public",
        processing_status: str = "processed",
        processing_error: str | None = None,
        file_size_bytes: int | None = None,
    ) -> int:
        """Atomically store/update a paper, pages, access rules, and embedded passages."""
        if len(passages) != len(embeddings):
            raise ValueError(
                f"Passage count ({len(passages)}) does not match embedding count ({len(embeddings)})."
            )
        if not paper.sha256 or not paper.pdf_path:
            raise ValueError("PaperMetadata must have `sha256` and `pdf_path` populated before storing.")

        title = _clean_pg_value(paper.title or extracted.title or paper.pdf_path.stem)
        authors = _clean_pg_value(paper.authors or extracted.authors)
        abstract = _clean_pg_value(paper.abstract or extracted.abstract)
        sections_json = _clean_pg_value([sec.to_summary_dict() for sec in extracted.sections])
        extra = _clean_pg_value(
            {
                **paper.extra_metadata,
                "pdf_metadata": extracted.pdf_metadata,
            }
        )
        size_bytes = file_size_bytes
        if size_bytes is None and Path(paper.pdf_path).is_file():
            size_bytes = Path(paper.pdf_path).stat().st_size

        with self._connect(with_vector=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO papers (
                        sha256, source, source_id, doi, arxiv_id, openalex_id,
                        title, authors, abstract, venue, published_year, published_date,
                        page_count, sections, pdf_path, source_url, extra_metadata,
                        owner_user_id, visibility, processing_status, processing_error,
                        file_size_bytes, ocr_pages
                    )
                    VALUES (
                        %(sha256)s, %(source)s, %(source_id)s, %(doi)s, %(arxiv_id)s, %(openalex_id)s,
                        %(title)s, %(authors)s, %(abstract)s, %(venue)s, %(published_year)s, %(published_date)s,
                        %(page_count)s, %(sections)s, %(pdf_path)s, %(source_url)s, %(extra_metadata)s,
                        %(owner_user_id)s, %(visibility)s, %(processing_status)s, %(processing_error)s,
                        %(file_size_bytes)s, %(ocr_pages)s
                    )
                    ON CONFLICT (sha256) DO UPDATE SET
                        source = EXCLUDED.source,
                        source_id = COALESCE(EXCLUDED.source_id, papers.source_id),
                        doi = COALESCE(EXCLUDED.doi, papers.doi),
                        arxiv_id = COALESCE(EXCLUDED.arxiv_id, papers.arxiv_id),
                        openalex_id = COALESCE(EXCLUDED.openalex_id, papers.openalex_id),
                        title = EXCLUDED.title,
                        authors = EXCLUDED.authors,
                        abstract = COALESCE(EXCLUDED.abstract, papers.abstract),
                        venue = COALESCE(EXCLUDED.venue, papers.venue),
                        published_year = COALESCE(EXCLUDED.published_year, papers.published_year),
                        published_date = COALESCE(EXCLUDED.published_date, papers.published_date),
                        page_count = EXCLUDED.page_count,
                        sections = EXCLUDED.sections,
                        pdf_path = EXCLUDED.pdf_path,
                        source_url = COALESCE(EXCLUDED.source_url, papers.source_url),
                        extra_metadata = EXCLUDED.extra_metadata,
                        owner_user_id = COALESCE(papers.owner_user_id, EXCLUDED.owner_user_id),
                        visibility = CASE WHEN papers.visibility = 'public' THEN 'public' ELSE EXCLUDED.visibility END,
                        processing_status = EXCLUDED.processing_status,
                        processing_error = EXCLUDED.processing_error,
                        file_size_bytes = COALESCE(EXCLUDED.file_size_bytes, papers.file_size_bytes),
                        ocr_pages = EXCLUDED.ocr_pages,
                        updated_at = NOW()
                    RETURNING id
                    """,
                    {
                        "sha256": paper.sha256,
                        "source": paper.source,
                        "source_id": _clean_pg_value(paper.source_id),
                        "doi": _clean_pg_value(paper.doi),
                        "arxiv_id": _clean_pg_value(paper.arxiv_id),
                        "openalex_id": _clean_pg_value(paper.openalex_id),
                        "title": title,
                        "authors": Jsonb(authors),
                        "abstract": abstract,
                        "venue": _clean_pg_value(paper.venue),
                        "published_year": paper.published_year,
                        "published_date": _clean_pg_value(paper.published_date),
                        "page_count": extracted.page_count,
                        "sections": Jsonb(sections_json),
                        "pdf_path": str(Path(paper.pdf_path).as_posix()),
                        "source_url": _clean_pg_value(paper.source_url),
                        "extra_metadata": Jsonb(extra),
                        "owner_user_id": owner_user_id,
                        "visibility": visibility,
                        "processing_status": processing_status,
                        "processing_error": _clean_pg_value(processing_error),
                        "file_size_bytes": size_bytes,
                        "ocr_pages": Jsonb(list(extracted.ocr_pages or [])),
                    },
                )
                row = cur.fetchone()
                paper_id = int(row["id"])

                if owner_user_id:
                    cur.execute(
                        """
                        INSERT INTO document_access (paper_id, user_id, access_level, granted_by)
                        VALUES (%s, %s, 'owner', %s)
                        ON CONFLICT (paper_id, user_id) DO NOTHING
                        """,
                        (paper_id, owner_user_id, owner_user_id),
                    )

                cur.execute("DELETE FROM document_pages WHERE paper_id = %s", (paper_id,))
                if extracted.pages:
                    cur.executemany(
                        """
                        INSERT INTO document_pages (paper_id, page_number, text, char_count, is_scanned, ocr_applied)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        [
                            (
                                paper_id,
                                p.page_number,
                                _clean_pg_value(p.text),
                                len(p.text),
                                bool(getattr(p, "is_scanned", False)),
                                bool(getattr(p, "ocr_applied", False)),
                            )
                            for p in extracted.pages
                        ],
                    )

                cur.execute("DELETE FROM passages WHERE paper_id = %s", (paper_id,))

                if passages:
                    rows = [
                        (
                            paper_id,
                            chunk.chunk_index,
                            _clean_pg_value(chunk.section_title),
                            chunk.page_start,
                            chunk.page_end,
                            chunk.char_start,
                            chunk.char_end,
                            chunk.token_count,
                            _clean_pg_value(chunk.text),
                            list(vec),
                            Jsonb(_clean_pg_value(chunk.metadata)),
                        )
                        for chunk, vec in zip(passages, embeddings, strict=True)
                    ]
                    cur.executemany(
                        """
                        INSERT INTO passages (
                            paper_id, chunk_index, section_title,
                            page_start, page_end, char_start, char_end,
                            token_count, text, embedding, metadata
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        rows,
                    )
            conn.commit()

        return paper_id

    def get_stats(self) -> dict[str, Any]:
        """Return counts of locally stored papers and passages grouped by source."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS paper_count FROM papers")
                paper_count = int(cur.fetchone()["paper_count"])
                cur.execute("SELECT COUNT(*) AS passage_count FROM passages")
                passage_count = int(cur.fetchone()["passage_count"])
                cur.execute(
                    """
                    SELECT source, COUNT(*) AS papers
                    FROM papers
                    GROUP BY source
                    ORDER BY source
                    """
                )
                by_source = {row["source"]: int(row["papers"]) for row in cur.fetchall()}
        return {
            "paper_count": paper_count,
            "passage_count": passage_count,
            "by_source": by_source,
        }

    def user_can_access_document(self, paper_id: int, user_id: str | None) -> bool:
        """Check strict document visibility / ownership / explicit grant permissions."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT 1
                    FROM papers p
                    WHERE p.id = %s
                      AND (
                        p.visibility = 'public'
                        OR (CAST(%s AS TEXT) IS NOT NULL AND p.owner_user_id = CAST(%s AS TEXT))
                        OR (CAST(%s AS TEXT) IS NOT NULL AND EXISTS (
                            SELECT 1 FROM document_access da
                            WHERE da.paper_id = p.id AND da.user_id = CAST(%s AS TEXT)
                        ))
                      )
                    LIMIT 1
                    """,
                    (int(paper_id), user_id, user_id, user_id, user_id),
                )
                return cur.fetchone() is not None

    def list_papers(self, limit: int = 25, *, authorized_user_id: str | None = None) -> list[dict[str, Any]]:
        """List accessible papers ordered with user-owned papers and recent additions first."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        p.id,
                        p.source,
                        p.title,
                        p.authors,
                        p.abstract,
                        p.doi,
                        p.arxiv_id,
                        p.openalex_id,
                        p.published_year,
                        p.page_count,
                        p.pdf_path,
                        p.source_url,
                        p.owner_user_id,
                        p.visibility,
                        p.processing_status,
                        p.processing_error,
                        p.file_size_bytes,
                        p.ocr_pages,
                        COUNT(ps.id) AS passage_count,
                        p.created_at
                    FROM papers p
                    LEFT JOIN passages ps ON ps.paper_id = p.id
                    WHERE (
                        p.visibility = 'public'
                        OR (CAST(%s AS TEXT) IS NOT NULL AND p.owner_user_id = CAST(%s AS TEXT))
                        OR (CAST(%s AS TEXT) IS NOT NULL AND EXISTS (
                            SELECT 1 FROM document_access da
                            WHERE da.paper_id = p.id AND da.user_id = CAST(%s AS TEXT)
                        ))
                    )
                    GROUP BY p.id
                    ORDER BY
                        CASE WHEN CAST(%s AS TEXT) IS NOT NULL AND p.owner_user_id = CAST(%s AS TEXT) THEN 0 ELSE 1 END,
                        p.created_at DESC,
                        p.id DESC
                    LIMIT %s
                    """,
                    (
                        authorized_user_id,
                        authorized_user_id,
                        authorized_user_id,
                        authorized_user_id,
                        authorized_user_id,
                        authorized_user_id,
                        limit,
                    ),
                )
                return list(cur.fetchall())

    def search_passages(
        self,
        query_embedding: Sequence[float],
        *,
        query_text: str | None = None,
        top_k: int = 5,
        source_filter: str | None = None,
        paper_id: int | None = None,
        authorized_user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve top-k authorized passages via hybrid pgvector cosine + PostgreSQL FTS ranking."""
        if len(query_embedding) != self.embedding_dim:
            raise ValueError(
                f"Query embedding dimension {len(query_embedding)} does not match {self.embedding_dim}."
            )

        query_vec = Vector(query_embedding)
        filters: list[str] = [
            "(p.visibility = 'public' "
            "OR (CAST(%(auth_uid)s AS TEXT) IS NOT NULL AND p.owner_user_id = CAST(%(auth_uid)s AS TEXT)) "
            "OR (CAST(%(auth_uid)s AS TEXT) IS NOT NULL AND EXISTS ("
            "SELECT 1 FROM document_access da WHERE da.paper_id = p.id AND da.user_id = CAST(%(auth_uid)s AS TEXT))))"
        ]
        params: dict[str, Any] = {
            "query_vec": query_vec,
            "limit": int(top_k),
            "cand_limit": max(int(top_k) * 6, 30),
            "auth_uid": authorized_user_id,
        }
        if source_filter:
            filters.append("p.source = %(source)s")
            params["source"] = source_filter
        if paper_id is not None:
            filters.append("ps.paper_id = %(paper_id)s")
            params["paper_id"] = int(paper_id)

        where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""
        or_terms = _build_or_search_query(query_text)
        wants_references = bool(
            query_text and any(k in query_text.lower() for k in ("reference", "citation", "bibliography"))
        )
        wants_summary = bool(
            query_text
            and any(k in query_text.lower() for k in ("summarize", "summary", "overview", "main findings", "conclusion", "about"))
        )

        if or_terms:
            params["or_terms"] = or_terms
            sql = f"""
                WITH ts_q AS (
                    SELECT websearch_to_tsquery('english', %(or_terms)s) AS q
                ),
                vec_candidates AS (
                    SELECT ps.id
                    FROM passages ps
                    INNER JOIN papers p ON p.id = ps.paper_id
                    {where_clause}
                    ORDER BY ps.embedding <=> %(query_vec)s
                    LIMIT %(cand_limit)s
                ),
                fts_candidates AS (
                    SELECT ps.id
                    FROM passages ps
                    INNER JOIN papers p ON p.id = ps.paper_id
                    CROSS JOIN ts_q
                    {where_clause + (' AND ' if where_clause else 'WHERE ')}
                        (to_tsvector('english', ps.text) @@ ts_q.q OR to_tsvector('english', p.title) @@ ts_q.q)
                    ORDER BY (
                        ts_rank_cd(to_tsvector('english', ps.text), ts_q.q)
                        + 1.5 * ts_rank_cd(to_tsvector('english', p.title), ts_q.q)
                    ) DESC
                    LIMIT %(cand_limit)s
                ),
                combined_ids AS (
                    SELECT id FROM vec_candidates
                    UNION
                    SELECT id FROM fts_candidates
                )
                SELECT
                    ps.id AS passage_id,
                    ps.paper_id,
                    ps.chunk_index,
                    ps.section_title,
                    ps.page_start,
                    ps.page_end,
                    ps.token_count,
                    ps.text AS passage,
                    p.title,
                    p.authors,
                    p.published_year AS year,
                    p.doi,
                    p.arxiv_id,
                    p.openalex_id,
                    p.source,
                    p.source_id,
                    p.source_url AS url,
                    p.pdf_path,
                    1.0 - (ps.embedding <=> %(query_vec)s) AS similarity,
                    ts_rank_cd(to_tsvector('english', ps.text), ts_q.q) AS text_rank,
                    ts_rank_cd(to_tsvector('english', p.title), ts_q.q) AS title_rank
                FROM combined_ids c
                INNER JOIN passages ps ON ps.id = c.id
                INNER JOIN papers p ON p.id = ps.paper_id
                CROSS JOIN ts_q
            """
        else:
            sql = f"""
                SELECT
                    ps.id AS passage_id,
                    ps.paper_id,
                    ps.chunk_index,
                    ps.section_title,
                    ps.page_start,
                    ps.page_end,
                    ps.token_count,
                    ps.text AS passage,
                    p.title,
                    p.authors,
                    p.published_year AS year,
                    p.doi,
                    p.arxiv_id,
                    p.openalex_id,
                    p.source,
                    p.source_id,
                    p.source_url AS url,
                    p.pdf_path,
                    1.0 - (ps.embedding <=> %(query_vec)s) AS similarity,
                    0.0 AS text_rank,
                    0.0 AS title_rank
                FROM passages ps
                INNER JOIN papers p ON p.id = ps.paper_id
                {where_clause}
                ORDER BY ps.embedding <=> %(query_vec)s
                LIMIT %(cand_limit)s
            """

        with self._connect(with_vector=True) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = list(cur.fetchall())

        scored: list[tuple[float, dict[str, Any]]] = []
        for row in rows:
            vec_sim = max(-1.0, min(1.0, float(row["similarity"])))
            text_boost = min(1.0, float(row.pop("text_rank", 0.0)))
            title_boost = min(1.0, float(row.pop("title_rank", 0.0)))
            token_count = int(row.pop("token_count", 100) or 0)
            chunk_idx = int(row.pop("chunk_index", 0) or 0)

            sec_lower = str(row.get("section_title") or "").lower()
            ref_penalty = (
                -0.12
                if (not wants_references and sec_lower in {"references", "bibliography"})
                else 0.0
            )
            short_penalty = -0.15 if token_count < 25 else 0.0
            summary_boost = (
                0.06
                if wants_summary
                and (
                    chunk_idx <= 3
                    or any(
                        key in sec_lower
                        for key in ("abstract", "executive summary", "introduction", "conclusion", "context")
                    )
                )
                else 0.0
            )
            hybrid_score = (
                0.82 * vec_sim
                + 0.12 * text_boost
                + 0.10 * title_boost
                + summary_boost
                + ref_penalty
                + short_penalty
            )
            row["similarity"] = round(vec_sim, 4)
            scored.append((hybrid_score, row))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [row for _, row in scored[:top_k]]

    def get_document_pages_text(
        self,
        paper_id: int,
        page_numbers: Sequence[int],
    ) -> dict[int, str]:
        """Fetch raw extracted text for specific page numbers from `document_pages`."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT page_number, text
                    FROM document_pages
                    WHERE paper_id = %s AND page_number = ANY(%s)
                    ORDER BY page_number ASC
                    """,
                    (int(paper_id), [int(p) for p in page_numbers]),
                )
                return {int(r["page_number"]): str(r["text"]) for r in cur.fetchall() if r.get("text")}

    def get_paper_passages(self, paper_id: int) -> list[dict[str, Any]]:
        """Fetch every passage of a paper in document reading order."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        ps.id AS passage_id,
                        ps.paper_id,
                        ps.chunk_index,
                        ps.section_title,
                        ps.page_start,
                        ps.page_end,
                        ps.token_count,
                        ps.text AS passage,
                        p.title,
                        p.authors,
                        p.published_year AS year,
                        p.doi,
                        p.arxiv_id,
                        p.openalex_id,
                        p.source,
                        p.source_id,
                        p.source_url AS url,
                        p.pdf_path,
                        1.0 AS similarity
                    FROM passages ps
                    INNER JOIN papers p ON p.id = ps.paper_id
                    WHERE ps.paper_id = %s
                    ORDER BY ps.chunk_index ASC
                    """,
                    (int(paper_id),),
                )
                return list(cur.fetchall())

    # ── Local user account & session management ───────────────────────────────

    def _ensure_member_row(
        self,
        cur: psycopg.Cursor[Any],
        *,
        user_id: str,
        email: str,
        full_name: str,
        role: str,
        department: str | None,
        bio: str | None,
        interests: list[str],
        homepage_url: str | None = None,
        publications_url: str | None = None,
    ) -> int:
        clean_role = role if role in {"student", "faculty", "researcher", "admin"} else "student"
        clean_dept = (department or "CSE").strip().upper()
        cur.execute("SELECT id FROM university_members WHERE user_id = %s OR email = %s LIMIT 1", (user_id, email))
        existing = cur.fetchone()
        if existing:
            mid = int(existing["id"])
            cur.execute(
                """
                UPDATE university_members
                SET user_id = %s,
                    name = %s,
                    role = %s,
                    department = %s,
                    interests = %s,
                    bio = COALESCE(%s, bio),
                    homepage_url = COALESCE(%s, homepage_url),
                    publications_url = COALESCE(%s, publications_url)
                WHERE id = %s
                """,
                (user_id, full_name, clean_role, clean_dept, Jsonb(interests), bio, homepage_url, publications_url, mid),
            )
            return mid

        member_key = f"cu_{clean_dept.lower()}_{user_id.replace('-', '')[:8]}"
        cur.execute(
            """
            INSERT INTO university_members (
                member_key, user_id, name, email, role, department, interests, bio, homepage_url, publications_url, joined_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
            RETURNING id
            """,
            (
                member_key,
                user_id,
                full_name,
                email,
                clean_role,
                clean_dept,
                Jsonb(interests),
                bio or f"{clean_role.title()} in {clean_dept} at XYZ University.",
                homepage_url,
                publications_url,
            ),
        )
        return int(cur.fetchone()["id"])

    def get_user_profile(self, user_id: str) -> dict[str, Any] | None:
        """Fetch an institutional user profile + linked member ID by local `user_id`."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        u.user_id, u.email, u.full_name, u.university_id, u.role,
                        u.department, u.batch_year, u.bio, u.homepage_url, u.publications_url,
                        u.interests, u.onboarding_completed,
                        COALESCE(u.is_blocked, FALSE) AS is_blocked, u.blocked_reason, u.blocked_at,
                        um.id AS member_id,
                        u.created_at, u.updated_at
                    FROM user_profiles u
                    LEFT JOIN university_members um ON um.user_id = u.user_id
                    WHERE u.user_id = %s
                    """,
                    (user_id,),
                )
                row = cur.fetchone()
                return dict(row) if row else None

    def get_user_auth_by_email(self, email: str) -> dict[str, Any] | None:
        """Fetch user profile plus stored `password_hash` for local login verification."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        u.user_id, u.email, u.password_hash, u.full_name, u.university_id, u.role,
                        u.department, u.batch_year, u.bio, u.homepage_url, u.publications_url,
                        u.interests, u.onboarding_completed,
                        COALESCE(u.is_blocked, FALSE) AS is_blocked, u.blocked_reason, u.blocked_at,
                        um.id AS member_id,
                        u.created_at, u.updated_at
                    FROM user_profiles u
                    LEFT JOIN university_members um ON um.user_id = u.user_id
                    WHERE u.email = %s
                    """,
                    (email.strip().lower(),),
                )
                row = cur.fetchone()
                return dict(row) if row else None

    def create_local_user(
        self,
        *,
        user_id: str,
        email: str,
        password_hash: str,
        full_name: str,
        university_id: str | None = None,
        role: str = "student",
        department: str | None = None,
        batch_year: int | None = None,
        bio: str | None = None,
        interests: list[str] | None = None,
        homepage_url: str | None = None,
        publications_url: str | None = None,
    ) -> dict[str, Any]:
        """Register a new local university account in PostgreSQL + researcher directory."""
        clean_email = email.strip().lower()
        clean_interests = list(interests or [])
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT user_id FROM user_profiles WHERE email = %s", (clean_email,))
                if cur.fetchone():
                    raise ValueError(f"An account for {clean_email} already exists.")
                cur.execute(
                    """
                    INSERT INTO user_profiles (
                        user_id, email, password_hash, full_name, university_id,
                        role, department, batch_year, bio, homepage_url, publications_url,
                        interests, onboarding_completed
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, FALSE)
                    RETURNING
                        user_id, email, full_name, university_id, role,
                        department, batch_year, bio, homepage_url, publications_url,
                        interests, onboarding_completed, created_at, updated_at
                    """,
                    (
                        user_id,
                        clean_email,
                        password_hash,
                        full_name.strip(),
                        university_id,
                        role,
                        department,
                        batch_year,
                        bio,
                        homepage_url,
                        publications_url,
                        Jsonb(clean_interests),
                    ),
                )
                row = dict(cur.fetchone())
                sync_commons_sequences(cur)
                member_id = self._ensure_member_row(
                    cur,
                    user_id=user_id,
                    email=clean_email,
                    full_name=full_name.strip(),
                    role=role,
                    department=department,
                    bio=bio,
                    interests=clean_interests,
                    homepage_url=homepage_url,
                    publications_url=publications_url,
                )
                row["member_id"] = member_id
            conn.commit()
        return row

    def upsert_user_profile(
        self,
        *,
        user_id: str,
        email: str,
        full_name: str,
        university_id: str | None = None,
        role: str = "student",
        department: str | None = None,
        batch_year: int | None = None,
        bio: str | None = None,
        interests: list[str] | None = None,
        password_hash: str | None = None,
        homepage_url: str | None = None,
        publications_url: str | None = None,
    ) -> dict[str, Any]:
        """Create or update a user's institutional profile and synced directory card."""
        clean_email = email.strip().lower()
        clean_interests = list(interests or [])
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO user_profiles (
                        user_id, email, password_hash, full_name, university_id, role,
                        department, batch_year, bio, homepage_url, publications_url, interests
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (user_id) DO UPDATE SET
                        email = EXCLUDED.email,
                        password_hash = COALESCE(EXCLUDED.password_hash, user_profiles.password_hash),
                        full_name = EXCLUDED.full_name,
                        university_id = COALESCE(EXCLUDED.university_id, user_profiles.university_id),
                        role = EXCLUDED.role,
                        department = COALESCE(EXCLUDED.department, user_profiles.department),
                        batch_year = EXCLUDED.batch_year,
                        bio = EXCLUDED.bio,
                        homepage_url = EXCLUDED.homepage_url,
                        publications_url = EXCLUDED.publications_url,
                        interests = EXCLUDED.interests,
                        updated_at = NOW()
                    RETURNING
                        user_id, email, full_name, university_id, role,
                        department, batch_year, bio, homepage_url, publications_url,
                        interests, onboarding_completed, created_at, updated_at
                    """,
                    (
                        user_id,
                        clean_email,
                        password_hash,
                        full_name.strip(),
                        university_id,
                        role,
                        department,
                        batch_year,
                        bio,
                        homepage_url,
                        publications_url,
                        Jsonb(clean_interests),
                    ),
                )
                row = dict(cur.fetchone())
                sync_commons_sequences(cur)
                row["member_id"] = self._ensure_member_row(
                    cur,
                    user_id=user_id,
                    email=clean_email,
                    full_name=full_name.strip(),
                    role=role,
                    department=department,
                    bio=bio,
                    interests=clean_interests,
                    homepage_url=homepage_url,
                    publications_url=publications_url,
                )
            conn.commit()
        return row

    def create_session(self, user_id: str, token_hash: str, *, ttl_days: int = 30) -> None:
        """Persist a local bearer session in PostgreSQL."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO user_sessions (token_hash, user_id, expires_at)
                    VALUES (%s, %s, NOW() + (%s || ' days')::interval)
                    ON CONFLICT (token_hash) DO UPDATE SET
                        user_id = EXCLUDED.user_id,
                        expires_at = EXCLUDED.expires_at
                    """,
                    (token_hash, user_id, int(ttl_days)),
                )
            conn.commit()

    def get_user_by_session_token_hash(self, token_hash: str) -> dict[str, Any] | None:
        """Look up an active non-expired session and return its user profile."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        u.user_id, u.email, u.full_name, u.university_id, u.role,
                        u.department, u.batch_year, u.bio, u.homepage_url, u.publications_url,
                        u.avatar_url, u.skills, u.topics, u.privacy_settings,
                        u.interests, u.onboarding_completed,
                        COALESCE(u.is_blocked, FALSE) AS is_blocked, u.blocked_reason, u.blocked_at,
                        um.id AS member_id,
                        u.created_at, u.updated_at
                    FROM user_sessions s
                    INNER JOIN user_profiles u ON u.user_id = s.user_id
                    LEFT JOIN university_members um ON um.user_id = u.user_id
                    WHERE s.token_hash = %s
                      AND s.expires_at > NOW()
                    """,
                    (token_hash,),
                )
                row = cur.fetchone()
                return dict(row) if row else None

    def delete_session(self, token_hash: str) -> None:
        """Revoke a local bearer session from PostgreSQL."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM user_sessions WHERE token_hash = %s", (token_hash,))
            conn.commit()

    # ── Multi-chat session persistence ────────────────────────────────────────

    @staticmethod
    def _summarize_chat_title(question: str, max_len: int = 46) -> str:
        clean = " ".join(question.split())
        if len(clean) <= max_len:
            return clean or "New chat"
        return clean[: max_len - 3].rstrip() + "..."

    def _existing_paper_id(self, cur: psycopg.Cursor[Any], paper_id: int | None) -> int | None:
        if paper_id is None:
            return None
        cur.execute("SELECT id FROM papers WHERE id = %s", (int(paper_id),))
        row = cur.fetchone()
        return int(row["id"]) if row else None

    def create_chat(
        self,
        *,
        title: str = "New chat",
        paper_id: int | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a persistent chat thread."""
        clean_title = (title or "New chat").strip() or "New chat"
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                valid_paper_id = self._existing_paper_id(cur, paper_id)
                cur.execute(
                    """
                    INSERT INTO chats (title, paper_id, user_id)
                    VALUES (%s, %s, %s)
                    RETURNING id, user_id, title, paper_id, created_at, updated_at
                    """,
                    (clean_title, valid_paper_id, user_id),
                )
                row = dict(cur.fetchone())
            conn.commit()
        row["message_count"] = 0
        return row

    def list_chats(self, limit: int = 50, *, user_id: str | None = None) -> list[dict[str, Any]]:
        """List saved chats ordered by most recently updated."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                if user_id is not None:
                    cur.execute(
                        """
                        SELECT
                            c.id,
                            c.user_id,
                            c.title,
                            c.paper_id,
                            c.created_at,
                            c.updated_at,
                            COUNT(m.id) AS message_count
                        FROM chats c
                        LEFT JOIN chat_messages m ON m.chat_id = c.id
                        WHERE c.user_id = %s
                        GROUP BY c.id
                        ORDER BY c.updated_at DESC, c.id DESC
                        LIMIT %s
                        """,
                        (user_id, limit),
                    )
                else:
                    cur.execute(
                        """
                        SELECT
                            c.id,
                            c.user_id,
                            c.title,
                            c.paper_id,
                            c.created_at,
                            c.updated_at,
                            COUNT(m.id) AS message_count
                        FROM chats c
                        LEFT JOIN chat_messages m ON m.chat_id = c.id
                        GROUP BY c.id
                        ORDER BY c.updated_at DESC, c.id DESC
                        LIMIT %s
                        """,
                        (limit,),
                    )
                return list(cur.fetchall())

    def get_chat(self, chat_id: int, *, user_id: str | None = None) -> dict[str, Any] | None:
        """Fetch a chat thread and all of its ordered messages."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                if user_id is not None:
                    cur.execute(
                        "SELECT id, user_id, title, paper_id, created_at, updated_at FROM chats WHERE id = %s AND user_id = %s",
                        (chat_id, user_id),
                    )
                else:
                    cur.execute(
                        "SELECT id, user_id, title, paper_id, created_at, updated_at FROM chats WHERE id = %s",
                        (chat_id,),
                    )
                chat = cur.fetchone()
                if not chat:
                    return None
                cur.execute(
                    """
                    SELECT
                        id, chat_id, role, content, intent, model, caption,
                        sources, verified_citations, created_at
                    FROM chat_messages
                    WHERE chat_id = %s
                    ORDER BY id ASC
                    """,
                    (chat_id,),
                )
                messages = list(cur.fetchall())
        result = dict(chat)
        result["messages"] = messages
        return result

    def update_chat(
        self,
        chat_id: int,
        *,
        user_id: str | None = None,
        title: str | None = None,
        paper_id: int | None = None,
        clear_paper: bool = False,
    ) -> dict[str, Any] | None:
        """Rename a conversation thread or switch its active document."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                if user_id is not None:
                    cur.execute(
                        "SELECT id, title, paper_id FROM chats WHERE id = %s AND user_id = %s",
                        (chat_id, user_id),
                    )
                else:
                    cur.execute("SELECT id, title, paper_id FROM chats WHERE id = %s", (chat_id,))
                chat = cur.fetchone()
                if not chat:
                    return None
                new_title = title.strip() if (title and title.strip()) else chat["title"]
                if clear_paper:
                    new_paper_id = None
                elif paper_id is not None:
                    new_paper_id = self._existing_paper_id(cur, paper_id)
                else:
                    new_paper_id = chat["paper_id"]

                cur.execute(
                    """
                    UPDATE chats
                    SET title = %s, paper_id = %s, updated_at = NOW()
                    WHERE id = %s
                    RETURNING id, user_id, title, paper_id, created_at, updated_at
                    """,
                    (new_title, new_paper_id, chat_id),
                )
                row = dict(cur.fetchone())
            conn.commit()
        return row

    def append_chat_turn(
        self,
        chat_id: int,
        *,
        question: str,
        answer: str,
        model: str | None = None,
        caption: str | None = None,
        sources: list[dict[str, Any]] | None = None,
        verified_citations: list[str] | None = None,
        paper_id: int | None = None,
        intent: str | None = None,
    ) -> bool:
        """Persist a completed user + assistant turn and auto-title new chats."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, title FROM chats WHERE id = %s", (chat_id,))
                chat = cur.fetchone()
                if not chat:
                    return False

                cur.execute(
                    """
                    INSERT INTO chat_messages (chat_id, role, content)
                    VALUES (%s, 'user', %s)
                    """,
                    (chat_id, question),
                )
                cur.execute(
                    """
                    INSERT INTO chat_messages (
                        chat_id, role, content, intent, model, caption, sources, verified_citations
                    )
                    VALUES (%s, 'assistant', %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        chat_id,
                        answer,
                        intent,
                        model,
                        caption,
                        Jsonb(sources or []),
                        Jsonb(verified_citations or []),
                    ),
                )

                valid_paper_id = self._existing_paper_id(cur, paper_id)
                new_title = (
                    self._summarize_chat_title(question)
                    if str(chat["title"]).strip().lower() in {"", "new chat"}
                    else chat["title"]
                )
                cur.execute(
                    """
                    UPDATE chats
                    SET title = %s,
                        paper_id = %s,
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (new_title, valid_paper_id, chat_id),
                )
            conn.commit()
        return True

    def delete_chat(self, chat_id: int, *, user_id: str | None = None) -> bool:
        """Delete a chat thread and its messages."""
        with self._connect(with_vector=False) as conn:
            with conn.cursor() as cur:
                if user_id is not None:
                    cur.execute(
                        "DELETE FROM chats WHERE id = %s AND user_id = %s RETURNING id",
                        (chat_id, user_id),
                    )
                else:
                    cur.execute("DELETE FROM chats WHERE id = %s RETURNING id", (chat_id,))
                deleted = cur.fetchone() is not None
            conn.commit()
        return deleted
