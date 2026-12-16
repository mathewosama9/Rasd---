"""webhooks: signed customer endpoints and their delivery outbox; old n8n / crm_webhook URLs carried over

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-07 22:00:00.000000

Only a URL a workspace saved for itself becomes that workspace's endpoint. A platform-wide row (workspace_id NULL)
or a server env URL is never copied into any workspace: it used to receive every workspace's campaigns. The old
provider rows are removed afterwards. A carried-over endpoint gets a new secret, which the customer reveals by
regenerating it in Settings → Integrations.

Downgrade writes each workspace's endpoint URLs back as its n8n / crm_webhook rows (`carry_back`) before dropping the
tables; secrets and delivery history are dropped with them.
"""

import json
import secrets
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
NOW = sa.text("now()")
# What each old key meant: n8n fired when a search finished, crm_webhook received qualified leads.
OLD_KEYS = {"n8n": ["campaign.finished"], "crm_webhook": ["lead.qualified"]}


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    ]


def carry_over(conn: sa.Connection) -> int:
    """Turn workspace-saved n8n / crm_webhook URLs into endpoints, then drop every old row. Returns how many."""
    from app.core.crypto import decrypt_secret, encrypt_secret
    from app.core.safe_http import UnsafeURLError, validate_url_shape

    pc = sa.table(
        "provider_configurations",
        sa.column("id", sa.Uuid()),
        sa.column("workspace_id", sa.Uuid()),
        sa.column("provider_key", sa.String()),
        sa.column("encrypted_credentials", sa.Text()),
    )
    ep = sa.table(
        "webhook_endpoints",
        sa.column("id", sa.Uuid()),
        sa.column("workspace_id", sa.Uuid()),
        sa.column("url", sa.String()),
        sa.column("encrypted_secret", sa.Text()),
        sa.column("events", JSON),
        sa.column("active", sa.Boolean()),
        sa.column("consecutive_failures", sa.Integer()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    rows = conn.execute(
        sa.select(pc.c.workspace_id, pc.c.provider_key, pc.c.encrypted_credentials).where(
            pc.c.provider_key.in_(list(OLD_KEYS)), pc.c.workspace_id.is_not(None)
        )
    ).all()
    by_target: dict[tuple, list[str]] = {}
    for workspace_id, key, token in rows:
        raw = decrypt_secret(token) if token else None
        try:
            url = (json.loads(raw).get("webhook_url") or "").strip() if raw else ""
            url = validate_url_shape(url) if url else ""
        except (ValueError, UnsafeURLError, AttributeError):
            url = ""  # unreadable, or an internal address: never carried into an endpoint
        if url:
            events = by_target.setdefault((workspace_id, url), [])
            events += [e for e in OLD_KEYS[key] if e not in events]
    now = datetime.now(UTC)
    order = ["lead.qualified", "lead.status_changed", "outreach.sent", "campaign.finished"]
    for (workspace_id, url), events in by_target.items():
        events = sorted(events, key=order.index)
        conn.execute(
            ep.insert().values(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                url=url,
                encrypted_secret=encrypt_secret("whsec_" + secrets.token_urlsafe(32)),
                events=events,
                active=True,
                consecutive_failures=0,
                created_at=now,
                updated_at=now,
            )
        )
    conn.execute(sa.delete(pc).where(pc.c.provider_key.in_(list(OLD_KEYS))))
    return len(by_target)


def carry_back(conn: sa.Connection) -> int:
    """Downgrade: give each workspace its old n8n / crm_webhook URL back from its endpoints, so going back to 0019
    loses no customer URL. The old keys held one URL each, so the oldest endpoint per event wins. What cannot go
    back: the signing secrets, the inbound route, and the delivery history (the old code had none of them)."""
    from app.core.crypto import encrypt_secret

    pc = sa.table(
        "provider_configurations",
        sa.column("id", sa.Uuid()),
        sa.column("workspace_id", sa.Uuid()),
        sa.column("provider_key", sa.String()),
        sa.column("enabled", sa.Boolean()),
        sa.column("encrypted_credentials", sa.Text()),
        sa.column("settings", JSON),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    ep = sa.table(
        "webhook_endpoints",
        sa.column("workspace_id", sa.Uuid()),
        sa.column("url", sa.String()),
        sa.column("events", JSON),
        sa.column("active", sa.Boolean()),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    rows = conn.execute(
        sa.select(ep.c.workspace_id, ep.c.url, ep.c.events, ep.c.active).order_by(ep.c.created_at)
    ).all()
    chosen: dict[tuple, tuple[str, bool]] = {}
    for workspace_id, url, events, active in rows:
        for key, meaning in OLD_KEYS.items():
            if any(e in (events or []) for e in meaning):
                chosen.setdefault((workspace_id, key), (url, bool(active)))
    now = datetime.now(UTC)
    for (workspace_id, key), (url, active) in chosen.items():
        conn.execute(
            pc.insert().values(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                provider_key=key,
                enabled=active,
                encrypted_credentials=encrypt_secret(json.dumps({"webhook_url": url})),
                settings={},
                created_at=now,
                updated_at=now,
            )
        )
    return len(chosen)


def upgrade() -> None:
    op.create_table(
        "webhook_endpoints",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("url", sa.String(1000), nullable=False),
        sa.Column("encrypted_secret", sa.Text(), nullable=False),
        sa.Column("events", JSON, nullable=False),
        sa.Column("active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("last_status", sa.String(16), nullable=True),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), server_default="0", nullable=False),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"], name="fk_webhook_endpoints_workspace_id_workspaces", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_webhook_endpoints"),
    )
    op.create_index("ix_webhook_endpoints_workspace_id", "webhook_endpoints", ["workspace_id"])
    op.create_table(
        "webhook_deliveries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("endpoint_id", sa.Uuid(), nullable=False),
        sa.Column("event", sa.String(40), nullable=False),
        sa.Column("payload", JSON, nullable=False),
        sa.Column("dedupe_key", sa.String(120), nullable=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("response_code", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["endpoint_id"],
            ["webhook_endpoints.id"],
            name="fk_webhook_deliveries_endpoint_id_webhook_endpoints",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_webhook_deliveries"),
        sa.UniqueConstraint("endpoint_id", "dedupe_key", name="uq_webhook_deliveries_dedupe"),
    )
    op.create_index("ix_webhook_deliveries_due", "webhook_deliveries", ["status", "next_attempt_at"])
    op.create_index("ix_webhook_deliveries_endpoint_created", "webhook_deliveries", ["endpoint_id", "created_at"])
    carry_over(op.get_bind())


def downgrade() -> None:
    carry_back(op.get_bind())  # before the tables go: the customers' URLs survive the downgrade
    op.drop_index("ix_webhook_deliveries_endpoint_created", table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_due", table_name="webhook_deliveries")
    op.drop_table("webhook_deliveries")
    op.drop_index("ix_webhook_endpoints_workspace_id", table_name="webhook_endpoints")
    op.drop_table("webhook_endpoints")
