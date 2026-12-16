"""schedules: recurring campaigns (weekly / monthly), new clients only

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-07 23:30:00.000000

A new table and a nullable column: nothing existing is rewritten. Downgrade drops the schedules (the cycle
campaigns they made stay, as ordinary campaigns).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "campaign_schedules",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("template_campaign_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("frequency", sa.String(10), nullable=False),
        sa.Column("anchor_day", sa.Integer(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("last_campaign_id", sa.Uuid(), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(32), nullable=True),
        sa.Column("paused_reason", sa.String(16), nullable=True),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"], name="fk_campaign_schedules_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["template_campaign_id"], ["campaigns.id"], name="fk_campaign_schedules_template_campaign_id_campaigns",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name="fk_campaign_schedules_created_by_users", ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["last_campaign_id"], ["campaigns.id"], name="fk_campaign_schedules_last_campaign_id_campaigns",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_campaign_schedules"),
        sa.UniqueConstraint("template_campaign_id", name="uq_campaign_schedules_template_campaign_id"),
    )
    op.create_index("ix_campaign_schedules_workspace_id", "campaign_schedules", ["workspace_id"])
    op.create_index("ix_campaign_schedules_due", "campaign_schedules", ["active", "next_run_at"])
    op.add_column("campaigns", sa.Column("schedule_id", sa.Uuid(), nullable=True))
    op.create_index("ix_campaigns_schedule_id", "campaigns", ["schedule_id"])


def downgrade() -> None:
    op.drop_index("ix_campaigns_schedule_id", table_name="campaigns")
    op.drop_column("campaigns", "schedule_id")
    op.drop_index("ix_campaign_schedules_due", table_name="campaign_schedules")
    op.drop_index("ix_campaign_schedules_workspace_id", table_name="campaign_schedules")
    op.drop_table("campaign_schedules")
