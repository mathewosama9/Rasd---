"""campaign lead delivery: the client gets exactly the count they asked for

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-10 12:00:00.000000

Two columns on campaign_leads. Leads already researched (enriched or scored) were shown to their clients before
this change, so they become "delivered" and stay visible; the rest start as "pending".
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "campaign_leads", sa.Column("delivery", sa.String(16), server_default="pending", nullable=False)
    )
    op.add_column("campaign_leads", sa.Column("promise", sa.Float(), server_default="0", nullable=False))
    op.create_index("ix_campaign_leads_delivery", "campaign_leads", ["delivery"])
    op.execute("UPDATE campaign_leads SET delivery = 'delivered' WHERE enriched OR scored")


def downgrade() -> None:
    op.drop_index("ix_campaign_leads_delivery", table_name="campaign_leads")
    op.drop_column("campaign_leads", "promise")
    op.drop_column("campaign_leads", "delivery")
