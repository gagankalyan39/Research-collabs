"""Admin audit logs, extended monitoring alert workflows, and evaluation run history.

Revision ID: 0005_admin_audit_and_monitoring
Revises: 0004_admin_account_moderation
Create Date: 2026-11-27
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0005_admin_audit_and_monitoring"
down_revision: Union[str, Sequence[str], None] = "0004_admin_account_moderation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ADMIN_AUDIT_UPGRADE_SQL = """
CREATE TABLE IF NOT EXISTS admin_audit_logs (
    id BIGSERIAL PRIMARY KEY,
    admin_user_id TEXT REFERENCES user_profiles(user_id) ON DELETE SET NULL,
    admin_email TEXT NOT NULL DEFAULT '',
    action_type TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_admin_audit_logs_created ON admin_audit_logs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_admin_audit_logs_admin ON admin_audit_logs(admin_user_id, created_at DESC);

ALTER TABLE monitoring_alerts ADD COLUMN IF NOT EXISTS moderation_notes TEXT;
ALTER TABLE monitoring_alerts ADD COLUMN IF NOT EXISTS action_history JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE monitoring_alerts DROP CONSTRAINT IF EXISTS monitoring_alerts_status_check;
ALTER TABLE monitoring_alerts
    ADD CONSTRAINT monitoring_alerts_status_check
    CHECK (status IN ('open', 'investigated', 'reviewed_confirmed', 'dismissed', 'resolved'));

CREATE TABLE IF NOT EXISTS evaluation_runs (
    id BIGSERIAL PRIMARY KEY,
    run_by_user_id TEXT REFERENCES user_profiles(user_id) ON DELETE SET NULL,
    evaluated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    dataset_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    results JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS idx_evaluation_runs_eval_at ON evaluation_runs(evaluated_at DESC);
"""


def upgrade() -> None:
    op.execute(ADMIN_AUDIT_UPGRADE_SQL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS evaluation_runs CASCADE")
    op.execute("DROP TABLE IF EXISTS admin_audit_logs CASCADE")
    op.execute("ALTER TABLE monitoring_alerts DROP CONSTRAINT IF EXISTS monitoring_alerts_status_check")
    op.execute(
        """
        ALTER TABLE monitoring_alerts
            ADD CONSTRAINT monitoring_alerts_status_check
            CHECK (status IN ('open', 'reviewed_confirmed', 'dismissed'))
        """
    )
    op.execute(
        """
        ALTER TABLE monitoring_alerts
            DROP COLUMN IF EXISTS action_history,
            DROP COLUMN IF EXISTS moderation_notes
        """
    )
