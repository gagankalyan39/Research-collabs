"""Chanakya Research Commons social networking, profile extensions, messaging, groups, shares, notifications & live external search cache.

Revision ID: 0003_social_network_and_external_search
Revises: 0002_dmw_complete_schema
Create Date: 2026-11-27
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0003_social_and_ext_search"
down_revision: Union[str, Sequence[str], None] = "0002_dmw_complete_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SOCIAL_UPGRADE_SQL = """
-- Feature 1: Extended Researcher Profile Fields & Publications
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS avatar_url TEXT;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS skills JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS topics JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS privacy_settings JSONB NOT NULL DEFAULT '{"show_email": false, "show_friends": true, "show_followers": true, "show_saved_papers": true, "allow_messages_from": "everyone", "allow_friend_requests": true}'::jsonb;

ALTER TABLE university_members ADD COLUMN IF NOT EXISTS avatar_url TEXT;
ALTER TABLE university_members ADD COLUMN IF NOT EXISTS skills JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE university_members ADD COLUMN IF NOT EXISTS topics JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE university_members ADD COLUMN IF NOT EXISTS privacy_settings JSONB NOT NULL DEFAULT '{"show_email": false, "show_friends": true, "show_followers": true, "show_saved_papers": true, "allow_messages_from": "everyone", "allow_friend_requests": true}'::jsonb;

CREATE TABLE IF NOT EXISTS user_publications (
    id BIGSERIAL PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    authors JSONB NOT NULL DEFAULT '[]'::jsonb,
    venue TEXT,
    published_year INTEGER,
    doi TEXT,
    arxiv_id TEXT,
    url TEXT,
    paper_id BIGINT REFERENCES papers(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_user_publications_user ON user_publications(user_id, published_year DESC NULLS LAST, id DESC);

-- Feature 2: External Scholarly Search Cache (OpenAlex, arXiv, Semantic Scholar)
CREATE TABLE IF NOT EXISTS external_search_cache (
    id BIGSERIAL PRIMARY KEY,
    cache_key TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,
    query_text TEXT NOT NULL,
    filters JSONB NOT NULL DEFAULT '{}'::jsonb,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    result_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ext_search_cache_expires ON external_search_cache(expires_at);
CREATE INDEX IF NOT EXISTS idx_ext_search_cache_source ON external_search_cache(source, query_text);

-- Feature 6: Friends, Requests & User Blocks (strictly separate from 1-way member_follows)
CREATE TABLE IF NOT EXISTS friend_requests (
    id BIGSERIAL PRIMARY KEY,
    sender_user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    receiver_user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'rejected', 'cancelled')),
    message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    responded_at TIMESTAMPTZ,
    CHECK (sender_user_id <> receiver_user_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_friend_req_pending_pair
    ON friend_requests (LEAST(sender_user_id, receiver_user_id), GREATEST(sender_user_id, receiver_user_id))
    WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS idx_friend_requests_receiver ON friend_requests(receiver_user_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_friend_requests_sender ON friend_requests(sender_user_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS friendships (
    user_low_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    user_high_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_low_id, user_high_id),
    CHECK (user_low_id < user_high_id)
);
CREATE INDEX IF NOT EXISTS idx_friendships_high ON friendships(user_high_id);

CREATE TABLE IF NOT EXISTS user_blocks (
    blocker_user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    blocked_user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (blocker_user_id, blocked_user_id),
    CHECK (blocker_user_id <> blocked_user_id)
);

-- Feature 3: Private 1-to-1 Messaging
CREATE TABLE IF NOT EXISTS conversations (
    id BIGSERIAL PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'direct' CHECK (kind IN ('direct')),
    direct_pair_key TEXT UNIQUE,
    created_by_user_id TEXT REFERENCES user_profiles(user_id) ON DELETE SET NULL,
    last_message_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS conversation_participants (
    conversation_id BIGINT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_read_at TIMESTAMPTZ,
    archived BOOLEAN NOT NULL DEFAULT FALSE,
    deleted_at TIMESTAMPTZ,
    cleared_before_at TIMESTAMPTZ,
    PRIMARY KEY (conversation_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_conv_participants_user ON conversation_participants(user_id, archived, deleted_at);

CREATE TABLE IF NOT EXISTS messages (
    id BIGSERIAL PRIMARY KEY,
    conversation_id BIGINT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    sender_user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    client_msg_id TEXT,
    content_type TEXT NOT NULL DEFAULT 'text' CHECK (content_type IN ('text', 'paper', 'external_paper', 'post', 'profile', 'link', 'document')),
    body TEXT NOT NULL DEFAULT '',
    shared_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (conversation_id, sender_user_id, client_msg_id)
);
CREATE INDEX IF NOT EXISTS idx_messages_conv_created ON messages(conversation_id, created_at DESC, id DESC);

-- Feature 4: Research Groups & Group Messaging
CREATE TABLE IF NOT EXISTS groups (
    id BIGSERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    topics JSONB NOT NULL DEFAULT '[]'::jsonb,
    department TEXT,
    cover_image_url TEXT,
    visibility TEXT NOT NULL DEFAULT 'public' CHECK (visibility IN ('public', 'private')),
    owner_user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_groups_visibility ON groups(visibility, updated_at DESC);

CREATE TABLE IF NOT EXISTS group_members (
    group_id BIGINT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('owner', 'admin', 'member')),
    last_read_at TIMESTAMPTZ,
    joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (group_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_group_members_user ON group_members(user_id);

CREATE TABLE IF NOT EXISTS group_join_requests (
    id BIGSERIAL PRIMARY KEY,
    group_id BIGINT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    note TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    reviewed_by_user_id TEXT REFERENCES user_profiles(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    reviewed_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_group_join_req_pending
    ON group_join_requests (group_id, user_id)
    WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS group_invitations (
    id BIGSERIAL PRIMARY KEY,
    group_id BIGINT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    inviter_user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    invitee_user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'declined')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    responded_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_group_invite_pending
    ON group_invitations (group_id, invitee_user_id)
    WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS group_messages (
    id BIGSERIAL PRIMARY KEY,
    group_id BIGINT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    sender_user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    client_msg_id TEXT,
    content_type TEXT NOT NULL DEFAULT 'text' CHECK (content_type IN ('text', 'paper', 'external_paper', 'post', 'profile', 'link', 'document')),
    body TEXT NOT NULL DEFAULT '',
    shared_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    parent_message_id BIGINT REFERENCES group_messages(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (group_id, sender_user_id, client_msg_id)
);
CREATE INDEX IF NOT EXISTS idx_group_messages_group_created ON group_messages(group_id, created_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS message_attachments (
    id BIGSERIAL PRIMARY KEY,
    message_id BIGINT REFERENCES messages(id) ON DELETE CASCADE,
    group_message_id BIGINT REFERENCES group_messages(id) ON DELETE CASCADE,
    uploader_user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    file_name TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    size_bytes BIGINT NOT NULL,
    paper_id BIGINT REFERENCES papers(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Feature 5: Internal Content Sharing
CREATE TABLE IF NOT EXISTS content_shares (
    id BIGSERIAL PRIMARY KEY,
    sender_user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    content_type TEXT NOT NULL CHECK (content_type IN ('paper', 'external_paper', 'post', 'profile', 'link', 'document')),
    content_id TEXT,
    target_type TEXT NOT NULL CHECK (target_type IN ('friend', 'conversation', 'group', 'group_discussion', 'copy_link')),
    recipient_user_id TEXT REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    conversation_id BIGINT REFERENCES conversations(id) ON DELETE CASCADE,
    group_id BIGINT REFERENCES groups(id) ON DELETE CASCADE,
    note TEXT,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_content_shares_recipient ON content_shares(recipient_user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_content_shares_sender ON content_shares(sender_user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_content_shares_group ON content_shares(group_id, created_at DESC);

-- Feature 7: Persistent Notifications
CREATE TABLE IF NOT EXISTS notifications (
    id BIGSERIAL PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    actor_user_id TEXT REFERENCES user_profiles(user_id) ON DELETE SET NULL,
    notif_type TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    link_path TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    dedup_key TEXT,
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    read_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_notifications_dedup_unread
    ON notifications (user_id, dedup_key)
    WHERE dedup_key IS NOT NULL AND is_read = FALSE;
CREATE INDEX IF NOT EXISTS idx_notifications_user_unread ON notifications(user_id, is_read, created_at DESC);
"""


def upgrade() -> None:
    op.execute(SOCIAL_UPGRADE_SQL)


def downgrade() -> None:
    for tbl in (
        "notifications",
        "content_shares",
        "message_attachments",
        "group_messages",
        "group_invitations",
        "group_join_requests",
        "group_members",
        "groups",
        "messages",
        "conversation_participants",
        "conversations",
        "user_blocks",
        "friendships",
        "friend_requests",
        "external_search_cache",
        "user_publications",
    ):
        op.execute(f"DROP TABLE IF EXISTS {tbl} CASCADE")
