"""Chanakya Research Commons DMW complete schema: F1 links/topics, F3 collections, F5 dedup/PageRank, F6 co-saves, F7 monitoring, F9 star views.

Revision ID: 0002_dmw_complete_schema
Revises: 0001_commons_schema
Create Date: 2026-11-27
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0002_dmw_complete_schema"
down_revision: Union[str, Sequence[str], None] = "0001_commons_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_UPGRADE_SQL = """
-- F1 & F2 enhancements: personal/publication links, topic follows, post links, admin spam review flag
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

-- F3 Research Library: shared campus items + personal saved items, collections & private notes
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
CREATE INDEX IF NOT EXISTS idx_univ_lib_doi ON university_library_items(doi) WHERE doi IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_univ_lib_arxiv ON university_library_items(arxiv_id) WHERE arxiv_id IS NOT NULL;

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

-- F5 Unified Search, Deduplication, Entity Resolution & Citation Graph Metrics
ALTER TABLE external_catalog_records ADD COLUMN IF NOT EXISTS embedding vector(384);
ALTER TABLE rss_articles ADD COLUMN IF NOT EXISTS embedding vector(384);
ALTER TABLE university_posts ADD COLUMN IF NOT EXISTS embedding vector(384);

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
CREATE INDEX IF NOT EXISTS idx_dedup_links_cluster ON dedup_record_links(cluster_id);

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
CREATE INDEX IF NOT EXISTS idx_author_entities_key ON author_entities(normalized_key);

CREATE TABLE IF NOT EXISTS paper_graph_metrics (
    paper_key TEXT PRIMARY KEY,
    paper_id BIGINT REFERENCES papers(id) ON DELETE CASCADE,
    openalex_id TEXT,
    pagerank FLOAT NOT NULL DEFAULT 0.0,
    in_degree INTEGER NOT NULL DEFAULT 0,
    out_degree INTEGER NOT NULL DEFAULT 0,
    computed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_paper_graph_paper_id ON paper_graph_metrics(paper_id);
CREATE INDEX IF NOT EXISTS idx_paper_graph_oa ON paper_graph_metrics(openalex_id);

CREATE TABLE IF NOT EXISTS user_search_history (
    id BIGSERIAL PRIMARY KEY,
    user_id TEXT REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    query TEXT NOT NULL,
    filters JSONB NOT NULL DEFAULT '{}'::jsonb,
    result_counts JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_user_search_history_user ON user_search_history(user_id, created_at DESC);

-- F6 Co-save Association Rules & Item-CF Matrix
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
CREATE INDEX IF NOT EXISTS idx_cosave_source_score ON paper_cosave_associations(source_paper_id, jaccard_cf DESC, co_count DESC);

-- F7 Trend Snapshots & Explainable Monitoring Alerts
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
CREATE INDEX IF NOT EXISTS idx_trend_snapshots_window ON trend_snapshots(window_days, is_spike, z_score DESC);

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
CREATE INDEX IF NOT EXISTS idx_monitoring_alerts_status ON monitoring_alerts(status, severity, created_at DESC);

-- F9 Dimensional Star Schema Views in PostgreSQL
CREATE OR REPLACE VIEW dim_department AS
SELECT DISTINCT
    department AS department_code,
    COUNT(DISTINCT id) AS member_count
FROM university_members
GROUP BY department;

CREATE OR REPLACE VIEW dim_member AS
SELECT
    m.id AS member_id,
    m.member_key,
    m.user_id,
    m.name,
    m.email,
    m.role,
    m.department,
    m.interests,
    m.spam_review_status,
    m.joined_at
FROM university_members m;

CREATE OR REPLACE VIEW dim_paper AS
SELECT
    p.id AS paper_id,
    p.sha256,
    p.title,
    p.source,
    p.department_tag,
    p.published_year,
    p.visibility,
    p.created_at,
    COALESCE(pgm.pagerank, 0.0) AS pagerank,
    COALESCE(pgm.in_degree, 0) AS citation_in_degree
FROM (
    SELECT
        p.*,
        NULLIF(SUBSTRING(p.pdf_path FROM 'data/library/([^/]+)/'), '') AS department_tag
    FROM papers p
) p
LEFT JOIN paper_graph_metrics pgm ON pgm.paper_id = p.id;

CREATE OR REPLACE VIEW fact_research_activity AS
SELECT
    ae.id AS event_id,
    ae.member_id,
    m.department,
    ae.event_type,
    ae.paper_id,
    COALESCE(LOWER(ae.topic), 'general') AS topic,
    DATE_TRUNC('day', ae.created_at) AS activity_day,
    DATE_TRUNC('week', ae.created_at) AS activity_week,
    DATE_TRUNC('month', ae.created_at) AS activity_month,
    ae.created_at
FROM activity_events ae
INNER JOIN university_members m ON m.id = ae.member_id;
"""


def upgrade() -> None:
    op.execute(_UPGRADE_SQL)


def downgrade() -> None:
    for view in ("fact_research_activity", "dim_paper", "dim_member", "dim_department"):
        op.execute(f"DROP VIEW IF EXISTS {view} CASCADE")
    for tbl in (
        "monitoring_alerts",
        "trend_snapshots",
        "paper_cosave_associations",
        "user_search_history",
        "paper_graph_metrics",
        "author_entities",
        "dedup_record_links",
        "dedup_clusters",
        "collection_items",
        "user_saved_items",
        "library_collections",
        "university_library_items",
        "user_followed_topics",
    ):
        op.execute(f"DROP TABLE IF EXISTS {tbl} CASCADE")
