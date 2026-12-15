"""Admin account moderation fields (is_blocked, blocked_reason, blocked_at, blocked_by_user_id).

Revision ID: 0004_admin_account_moderation
Revises: 0003_social_and_ext_search
Create Date: 2026-11-27
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0004_admin_account_moderation"
down_revision: Union[str, Sequence[str], None] = "0003_social_and_ext_search"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ADMIN_MODERATION_UPGRADE_SQL = """
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS is_blocked BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS blocked_reason TEXT;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS blocked_at TIMESTAMPTZ;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS blocked_by_user_id TEXT REFERENCES user_profiles(user_id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS idx_user_profiles_blocked ON user_profiles(is_blocked);
"""


def upgrade() -> None:
    op.execute(ADMIN_MODERATION_UPGRADE_SQL)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_user_profiles_blocked")
    op.execute(
        """
        ALTER TABLE user_profiles
            DROP COLUMN IF EXISTS blocked_by_user_id,
            DROP COLUMN IF EXISTS blocked_at,
            DROP COLUMN IF EXISTS blocked_reason,
            DROP COLUMN IF EXISTS is_blocked
        """
    )
