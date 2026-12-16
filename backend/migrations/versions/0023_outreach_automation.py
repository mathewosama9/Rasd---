"""outreach automation: writing style, templates, the draft review queue and a campaign's outreach mode

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-16 12:00:00.000000

Two new tables and new nullable / defaulted columns: nothing existing is rewritten. Existing drafts keep the
"draft" status (written by hand, never queued), and existing campaigns get an empty outreach setting (off).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.text("now()")
JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "outreach_templates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("subject", sa.String(300), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"], name="fk_outreach_templates_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_outreach_templates"),
    )
    op.create_index("ix_outreach_templates_workspace_id", "outreach_templates", ["workspace_id"])

    op.create_table(
        "writing_styles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("instructions", sa.Text(), server_default="", nullable=False),
        sa.Column("signature", sa.Text(), server_default="", nullable=False),
        sa.Column("samples", JSON, nullable=False),
        sa.Column("examples", JSON, nullable=False),
        sa.Column("tone", sa.String(32), server_default="professional", nullable=False),
        sa.Column("length", sa.String(16), server_default="short", nullable=False),
        sa.Column("default_template_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"], name="fk_writing_styles_workspace_id_workspaces", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["default_template_id"], ["outreach_templates.id"],
            name="fk_writing_styles_default_template_id_outreach_templates", ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_writing_styles"),
        sa.UniqueConstraint("workspace_id", name="uq_writing_styles_workspace_id"),
    )

    op.add_column("campaigns", sa.Column("outreach", JSON, server_default="{}", nullable=False))
    op.add_column("campaign_leads", sa.Column("outreach_state", sa.String(16), nullable=True))

    op.add_column("outreach_drafts", sa.Column("status", sa.String(16), server_default="draft", nullable=False))
    op.add_column("outreach_drafts", sa.Column("campaign_id", sa.Uuid(), nullable=True))
    op.add_column("outreach_drafts", sa.Column("contact_id", sa.Uuid(), nullable=True))
    op.add_column("outreach_drafts", sa.Column("template_id", sa.Uuid(), nullable=True))
    op.add_column("outreach_drafts", sa.Column("send_after", sa.DateTime(timezone=True), nullable=True))
    op.add_column("outreach_drafts", sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("outreach_drafts", sa.Column("error", sa.String(32), nullable=True))
    op.add_column("outreach_drafts", sa.Column("approved_by", sa.Uuid(), nullable=True))
    op.add_column(
        "outreach_drafts", sa.Column("original_subject", sa.String(300), server_default="", nullable=False)
    )
    op.add_column("outreach_drafts", sa.Column("original_body", sa.Text(), server_default="", nullable=False))
    op.create_foreign_key(
        "fk_outreach_drafts_campaign_id_campaigns", "outreach_drafts", "campaigns", ["campaign_id"], ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_outreach_drafts_contact_id_business_contacts", "outreach_drafts", "business_contacts", ["contact_id"],
        ["id"], ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_outreach_drafts_template_id_outreach_templates", "outreach_drafts", "outreach_templates",
        ["template_id"], ["id"], ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_outreach_drafts_approved_by_users", "outreach_drafts", "users", ["approved_by"], ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_outreach_drafts_status", "outreach_drafts", ["status"])
    op.create_index("ix_outreach_drafts_campaign_id", "outreach_drafts", ["campaign_id"])
    op.create_index("ix_outreach_drafts_send_after", "outreach_drafts", ["send_after"])


def downgrade() -> None:
    op.drop_index("ix_outreach_drafts_send_after", table_name="outreach_drafts")
    op.drop_index("ix_outreach_drafts_campaign_id", table_name="outreach_drafts")
    op.drop_index("ix_outreach_drafts_status", table_name="outreach_drafts")
    for fk in (
        "fk_outreach_drafts_approved_by_users",
        "fk_outreach_drafts_template_id_outreach_templates",
        "fk_outreach_drafts_contact_id_business_contacts",
        "fk_outreach_drafts_campaign_id_campaigns",
    ):
        op.drop_constraint(fk, "outreach_drafts", type_="foreignkey")
    for col in (
        "original_body", "original_subject", "approved_by", "error", "sent_at", "send_after", "template_id",
        "contact_id", "campaign_id", "status",
    ):
        op.drop_column("outreach_drafts", col)
    op.drop_column("campaign_leads", "outreach_state")
    op.drop_column("campaigns", "outreach")
    op.drop_table("writing_styles")
    op.drop_index("ix_outreach_templates_workspace_id", table_name="outreach_templates")
    op.drop_table("outreach_templates")
