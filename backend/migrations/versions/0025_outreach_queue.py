"""outreach queue: approval order, sending hours and the time of the next email

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-29 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("outreach_drafts", sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("outreach_drafts", sa.Column("follow_up_days", sa.Integer(), nullable=True))
    op.add_column(
        "workspaces", sa.Column("outreach_hours", sa.String(length=16), server_default="business", nullable=False)
    )
    op.add_column("workspaces", sa.Column("outreach_next_at", sa.DateTime(timezone=True), nullable=True))
    # Emails approved before the queue existed keep their order.
    op.execute(
        "UPDATE outreach_drafts SET approved_at = COALESCE(send_after, updated_at)"
        " WHERE status IN ('approved', 'sending')"
    )


def downgrade() -> None:
    op.drop_column("workspaces", "outreach_next_at")
    op.drop_column("workspaces", "outreach_hours")
    op.drop_column("outreach_drafts", "follow_up_days")
    op.drop_column("outreach_drafts", "approved_at")
