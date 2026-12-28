"""Outreach tracking: every message or call the customer makes to a lead is one OutreachActivity.

Nothing here sends anything by itself. WhatsApp is a wa.me link the customer opens (the click is logged), email
goes out one message at a time from the customer's own mailbox (services/outreach_mail.py).
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, NotFound
from app.models import Business, BusinessContact, OutreachActivity, OutreachDraft
from app.models.enums import CrmStatus

SENT_WHATSAPP = "sent_whatsapp"
SENT_EMAIL = "sent_email"
EMAIL_FAILED = "email_failed"
REPLIED = "replied"
CALL = "call"
TYPES = (SENT_WHATSAPP, SENT_EMAIL, EMAIL_FAILED, REPLIED, CALL)
# Customers log these themselves; email results are recorded only by the send endpoint, never by hand.
LOGGABLE = (SENT_WHATSAPP, REPLIED, CALL)
CONTACTED = (SENT_WHATSAPP, SENT_EMAIL, CALL)

DEFAULT_FOLLOW_UP_DAYS = 3
# Statuses before first contact: a message or call moves them to "contacted". Later ones (replied, meeting, won,
# lost) are never moved back.
BEFORE_CONTACT = (CrmStatus.NEW, CrmStatus.REVIEWED, CrmStatus.QUALIFIED, CrmStatus.READY_FOR_OUTREACH)
BEFORE_REPLY = (*BEFORE_CONTACT, CrmStatus.CONTACTED)
# A due follow-up only counts while the conversation is still open.
CLOSED = (CrmStatus.WON, CrmStatus.LOST, CrmStatus.DO_NOT_CONTACT)


class OutreachRefused(AppError):
    status_code = 409


async def contact_of(db: AsyncSession, business: Business, contact_id: uuid.UUID | None) -> BusinessContact | None:
    if contact_id is None:
        return None
    contact = await db.get(BusinessContact, contact_id)
    if contact is None or contact.business_id != business.id:
        raise NotFound("Contact not found")
    return contact


async def draft_of(
    db: AsyncSession, business: Business, draft_id: uuid.UUID | None, *, lock: bool = False
) -> OutreachDraft | None:
    if draft_id is None:
        return None
    draft = await db.get(OutreachDraft, draft_id, with_for_update=lock)
    if draft is None or draft.business_id != business.id:
        raise NotFound("Draft not found")
    return draft


def _set_status(db: AsyncSession, business: Business, user_id: uuid.UUID | None, new: str, allowed: tuple) -> None:
    if business.crm_status in allowed and business.crm_status != new:
        db.add(
            OutreachActivity(
                business_id=business.id,
                user_id=user_id,
                type="status_change",
                payload={"from": business.crm_status, "to": new},
            )
        )
        business.crm_status = new


def record(
    db: AsyncSession,
    business: Business,
    user_id: uuid.UUID | None,
    kind: str,
    payload: dict,
    *,
    follow_up_days: int | None = DEFAULT_FOLLOW_UP_DAYS,
    now: datetime | None = None,
) -> OutreachActivity:
    """Record one outreach event and move the lead along.

    A message or a call: the lead becomes "contacted" (when it was not further along), `last_contacted_at` is now,
    and the follow-up is `follow_up_days` from now (None = no follow-up). A reply: the lead becomes "replied" and
    the follow-up date is what the customer chose (None clears it). A failed email changes nothing but the log.
    """
    if kind not in TYPES:
        raise ValueError(kind)
    now = now or datetime.now(UTC)
    activity = OutreachActivity(business_id=business.id, user_id=user_id, type=kind, payload=payload)
    db.add(activity)
    if kind == EMAIL_FAILED:
        return activity
    if kind in CONTACTED:
        _set_status(db, business, user_id, CrmStatus.CONTACTED, BEFORE_CONTACT)
        business.last_contacted_at = now
    elif kind == REPLIED:
        _set_status(db, business, user_id, CrmStatus.REPLIED, BEFORE_REPLY)
    business.follow_up_at = now + timedelta(days=follow_up_days) if follow_up_days else None
    return activity


def due_condition(now: datetime | None = None):  # noqa: ANN201 - a SQLAlchemy boolean clause
    now = now or datetime.now(UTC)
    return (
        Business.follow_up_at.is_not(None),
        Business.follow_up_at <= now,
        Business.crm_status.not_in(CLOSED),
        Business.deleted_at.is_(None),
    )


async def due_count(db: AsyncSession, workspace_id: uuid.UUID, now: datetime | None = None) -> int:
    return (
        await db.scalar(
            select(func.count()).select_from(Business).where(Business.workspace_id == workspace_id, *due_condition(now))
        )
        or 0
    )
