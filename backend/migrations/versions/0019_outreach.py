"""outreach: when a lead was last contacted and when to follow up; the admin's daily email cap per workspace

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-07 18:00:00.000000

Safe on a large live database: nullable columns and a constant default are catalog-only changes, and the indexes
are built CONCURRENTLY outside the migration transaction.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("businesses", sa.Column("follow_up_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("businesses", sa.Column("last_contacted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "platform_settings",
        sa.Column("outreach_daily_limit", sa.Integer(), server_default="50", nullable=False),
    )
    with op.get_context().autocommit_block():
        # "Follow-ups due" reads one workspace's leads with a date set; most leads never get one.
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_businesses_ws_follow_up "
            "ON businesses (workspace_id, follow_up_at) WHERE follow_up_at IS NOT NULL"
        )
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_businesses_last_contacted_at ON businesses (last_contacted_at)"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_businesses_last_contacted_at")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_businesses_ws_follow_up")
    op.drop_column("platform_settings", "outreach_daily_limit")
    op.drop_column("businesses", "last_contacted_at")
    op.drop_column("businesses", "follow_up_at")
