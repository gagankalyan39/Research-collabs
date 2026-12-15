"""Chanakya Research Commons normalized schema and idempotent extensions.

Revision ID: 0001_commons_schema
Revises:
Create Date: 2026-11-27
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0001_commons_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_UPGRADE_SQL = """
CREATE EXTENSION IF NOT EXISTS vector;

ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS password_hash TEXT;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS onboarding_completed BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE university_members ADD COLUMN IF NOT EXISTS user_id TEXT;
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'uq_university_members_user_id'
  ) THEN
    ALTER TABLE university_members ADD CONSTRAINT uq_university_members_user_id UNIQUE (user_id);
  END IF;
END $$;

ALTER TABLE papers ADD COLUMN IF NOT EXISTS owner_user_id TEXT;
ALTER TABLE papers ADD COLUMN IF NOT EXISTS visibility TEXT NOT NULL DEFAULT 'public';
ALTER TABLE papers ADD COLUMN IF NOT EXISTS processing_status TEXT NOT NULL DEFAULT 'processed';
ALTER TABLE papers ADD COLUMN IF NOT EXISTS processing_error TEXT;
ALTER TABLE papers ADD COLUMN IF NOT EXISTS file_size_bytes BIGINT;
ALTER TABLE papers ADD COLUMN IF NOT EXISTS ocr_pages JSONB NOT NULL DEFAULT '[]'::jsonb;
CREATE INDEX IF NOT EXISTS idx_papers_owner_visibility ON papers(owner_user_id, visibility);

ALTER TABLE university_posts ADD COLUMN IF NOT EXISTS share_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE university_posts ADD COLUMN IF NOT EXISTS is_deleted BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE university_posts ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS intent TEXT;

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
    action_type TEXT NOT NULL CHECK (
        action_type IN (
            'impression', 'view', 'meaningful_read', 'upvote', 'remove_upvote',
            'save', 'unsave', 'comment', 'share', 'follow', 'unfollow',
            'hide', 'unhide', 'report', 'onboarding_interest', 'search'
        )
    ),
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
"""


def upgrade() -> None:
    op.execute(_UPGRADE_SQL)


def downgrade() -> None:
    # Keep destructive drops guarded; revert added platform tables if requested.
    for tbl in (
        "document_pages",
        "document_access",
        "recommendation_settings",
        "feed_impressions",
        "user_interest_scores",
        "user_activity",
        "post_reports",
        "hidden_posts",
        "post_views",
        "saved_posts",
        "post_votes",
        "post_interests",
        "user_interests",
        "interests",
    ):
        op.execute(f"DROP TABLE IF EXISTS {tbl} CASCADE")
