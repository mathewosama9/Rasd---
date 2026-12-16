"""Customer webhooks (services/webhooks.py): signed events out to n8n / Zapier / Make / any CRM, and updates back in.

The outbox follows `notification_deliveries`: a row is written in the same transaction as the event, and the notify
worker sends it with retries and backoff.
"""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, JSONType, Timestamps, UUIDPk, utcnow


class WebhookEndpoint(UUIDPk, Timestamps, Base):
    """One URL a workspace sends events to. Belongs to that workspace only: there is no platform-wide endpoint."""

    __tablename__ = "webhook_endpoints"

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    url: Mapped[str] = mapped_column(String(1000))
    # Fernet-encrypted signing secret; shown to the customer once, when created or regenerated.
    encrypted_secret: Mapped[str] = mapped_column(Text)
    events: Mapped[list] = mapped_column(JSONType, default=list)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    last_status: Mapped[str | None] = mapped_column(String(16))  # ok | failing | disabled
    last_error: Mapped[str | None] = mapped_column(String(500))
    last_success_at: Mapped[datetime | None]
    # Failed attempts in a row across deliveries; past the limit the endpoint is switched off.
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    disabled_at: Mapped[datetime | None]


class WebhookDelivery(UUIDPk, Timestamps, Base):
    """Outbox row: one event for one endpoint. Its id is sent as X-Rasd-Delivery so receivers can drop repeats."""

    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        Index("ix_webhook_deliveries_due", "status", "next_attempt_at"),
        Index("ix_webhook_deliveries_endpoint_created", "endpoint_id", "created_at"),
        # Events that must go out once (lead.qualified per lead): a second emit with the same key is dropped.
        UniqueConstraint("endpoint_id", "dedupe_key", name="uq_webhook_deliveries_dedupe"),
    )

    endpoint_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("webhook_endpoints.id", ondelete="CASCADE"))
    event: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSONType, default=dict)
    dedupe_key: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending | sent | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(default=utcnow)
    response_code: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(String(500))
    sent_at: Mapped[datetime | None]
