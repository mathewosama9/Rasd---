"""Recurring campaigns (services/schedules.py): a campaign repeated every week or month for new clients only.

Each cycle is a copy of the template campaign made with that day's platform research settings and
`exclude_duplicates` on, so clients the workspace already has are skipped and never charged again.
"""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, UUIDPk

WEEKLY, MONTHLY = "weekly", "monthly"
FREQUENCIES = (WEEKLY, MONTHLY)
# Why a schedule stopped; it never restarts on its own (the customer presses resume).
PAUSE_REASONS = ("credits", "trial", "pending", "suspended", "no_sources", "manual")


class CampaignSchedule(UUIDPk, Timestamps, Base):
    __tablename__ = "campaign_schedules"
    __table_args__ = (Index("ix_campaign_schedules_due", "active", "next_run_at"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    # One schedule per campaign. Deleting the campaign (soft delete in the API) removes its schedule.
    template_campaign_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), unique=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    frequency: Mapped[str] = mapped_column(String(10), default=WEEKLY)
    # Day of the month monthly cycles aim for (31 lands on the last day of shorter months, then back to 31).
    anchor_day: Mapped[int] = mapped_column(Integer, default=1)
    next_run_at: Mapped[datetime]
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    last_campaign_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"))
    last_run_at: Mapped[datetime | None]
    last_status: Mapped[str | None] = mapped_column(String(32))  # started | postponed | paused | <campaign status>
    paused_reason: Mapped[str | None] = mapped_column(String(16))
    paused_at: Mapped[datetime | None]
