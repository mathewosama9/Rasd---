"""The outreach review queue: drafts written for campaign leads, to edit, approve (send), skip or cancel."""

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import DB, CurrentPrincipal, audit, require_role
from app.core.errors import Conflict, NotFound
from app.models import Business, BusinessContact, Campaign, OutreachDraft
from app.models.enums import Role
from app.schemas.common import Message, Page
from app.services import drafts as svc
from app.services import outreach_mail as mail
from app.services import pitch as pitch_svc

router = APIRouter(prefix="/outreach", tags=["outreach"])

EDITABLE = (svc.DRAFT, svc.PENDING, svc.APPROVED, svc.FAILED)


class Recipient(BaseModel):
    id: uuid.UUID
    value: str
    person_name: str | None = None
    person_role: str | None = None


class QueueItem(BaseModel):
    id: uuid.UUID
    status: str
    business_id: uuid.UUID
    business_name: str
    city: str | None = None
    campaign_id: uuid.UUID | None = None
    campaign_name: str | None = None
    contact_id: uuid.UUID | None = None
    recipients: list[Recipient]
    email_subject: str
    email_body: str
    language: str
    edited: bool
    send_after: datetime | None = None
    sent_at: datetime | None = None
    error: str | None = None
    created_at: datetime


class DraftPatch(BaseModel):
    email_subject: str | None = Field(default=None, min_length=1, max_length=300)
    email_body: str | None = Field(default=None, min_length=1, max_length=20_000)
    contact_id: uuid.UUID | None = None


class BulkIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    action: Literal["approve", "skip"]


class BulkOut(BaseModel):
    changed: int


def _recipients(contacts: list[BusinessContact]) -> list[Recipient]:
    return [
        Recipient(id=c.id, value=c.value, person_name=c.person_name, person_role=c.person_role)
        for c in contacts
        if (c.type == "email" or (c.type == "person" and "@" in c.value))
        and not c.is_suppressed
        and c.verification_status != "invalid"
    ]


async def _items(db, rows: list[tuple[OutreachDraft, Business, str | None]]) -> list[QueueItem]:  # noqa: ANN001
    ids = [b.id for _, b, _ in rows]
    contacts: dict[uuid.UUID, list[BusinessContact]] = {i: [] for i in ids}
    if ids:
        for c in (await db.scalars(select(BusinessContact).where(BusinessContact.business_id.in_(ids)))).all():
            contacts[c.business_id].append(c)
    return [
        QueueItem(
            id=d.id, status=d.status, business_id=b.id, business_name=b.name, city=b.city,
            campaign_id=d.campaign_id, campaign_name=name, contact_id=d.contact_id,
            recipients=_recipients(contacts[b.id]), email_subject=d.email_subject, email_body=d.email_body,
            language=d.language,
            edited=bool(d.original_body) and (d.email_body != d.original_body or d.email_subject != d.original_subject),
            send_after=d.send_after, sent_at=d.sent_at, error=d.error, created_at=d.created_at,
        )
        for d, b, name in rows
    ]


async def _own(db, workspace_id: uuid.UUID, draft_id: uuid.UUID) -> tuple[OutreachDraft, Business]:  # noqa: ANN001
    """This workspace's draft, locked until the commit: the automatic sender skips a draft being changed here, and a
    change waits for (then sees) the status another request or the sender gave it."""
    row = (
        await db.execute(
            select(OutreachDraft, Business)
            .join(Business, Business.id == OutreachDraft.business_id)
            .where(OutreachDraft.id == draft_id, Business.workspace_id == workspace_id, Business.deleted_at.is_(None))
            .with_for_update(of=OutreachDraft)
        )
    ).first()
    if row is None:
        raise NotFound("Draft not found")
    return row[0], row[1]


async def _item(db, d: OutreachDraft, b: Business) -> QueueItem:  # noqa: ANN001
    name = await db.scalar(select(Campaign.name).where(Campaign.id == d.campaign_id)) if d.campaign_id else None
    return (await _items(db, [(d, b, name)]))[0]


@router.get("/drafts", response_model=Page[QueueItem])
async def list_drafts(
    p: CurrentPrincipal,
    db: DB,
    status: Literal["pending_review", "approved", "sent", "failed", "skipped"] = "pending_review",
    campaign_id: uuid.UUID | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
) -> Page[QueueItem]:
    statuses = (svc.APPROVED, svc.SENDING) if status == svc.APPROVED else (status,)
    q = (
        select(OutreachDraft, Business, Campaign.name)
        .join(Business, Business.id == OutreachDraft.business_id)
        .outerjoin(Campaign, Campaign.id == OutreachDraft.campaign_id)
        .where(
            Business.workspace_id == p.workspace_id,
            Business.deleted_at.is_(None),
            OutreachDraft.status.in_(statuses),
        )
    )
    if campaign_id is not None:
        q = q.where(OutreachDraft.campaign_id == campaign_id)
    total = await db.scalar(select(func.count()).select_from(q.subquery())) or 0
    order = OutreachDraft.send_after if status == svc.APPROVED else OutreachDraft.created_at.desc()
    rows = (await db.execute(q.order_by(order).offset((page - 1) * page_size).limit(page_size))).all()
    return Page(items=await _items(db, [tuple(r) for r in rows]), total=total, page=page, page_size=page_size)


@router.get("/drafts/counts")
async def draft_counts(p: CurrentPrincipal, db: DB, campaign_id: uuid.UUID | None = None) -> dict[str, int]:
    return await svc.counts(db, p.workspace_id, campaign_id)


@router.patch("/drafts/{draft_id}", response_model=QueueItem, dependencies=[require_role(Role.ANALYST)])
async def edit_draft(draft_id: uuid.UUID, body: DraftPatch, p: CurrentPrincipal, db: DB) -> QueueItem:
    """Save the customer's edits (they also teach the writing style once the email is sent)."""
    d, b = await _own(db, p.workspace_id, draft_id)
    if d.status not in EDITABLE:
        raise Conflict("This email was already sent or skipped", code="not_editable")
    if body.contact_id is not None:
        contact = await db.get(BusinessContact, body.contact_id)
        if contact is None or contact.business_id != b.id:
            raise NotFound("Contact not found")
        d.contact_id = contact.id
    if body.email_subject is not None:
        d.email_subject = body.email_subject
    if body.email_body is not None:
        d.email_body = body.email_body
    if d.status == svc.FAILED:
        d.status, d.error = svc.PENDING, None
    await db.commit()
    return await _item(db, d, b)


@router.post("/drafts/{draft_id}/approve", response_model=QueueItem, dependencies=[require_role(Role.ANALYST)])
async def approve_draft(draft_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> QueueItem:
    """Approve and send this email now, from the workspace's own mailbox."""
    d, b = await _own(db, p.workspace_id, draft_id)
    if d.status not in EDITABLE:
        raise Conflict("This email was already sent or skipped", code="not_editable")
    contact = await db.get(BusinessContact, d.contact_id) if d.contact_id else None
    if contact is None or contact.business_id != b.id:
        raise Conflict("Choose who this email goes to", code="no_recipient")
    d.approved_by = p.user.id
    await svc.send_email(db, b, contact, d.email_subject, d.email_body, user_id=p.user.id, draft=d)
    await audit(db, p, "outreach.email_sent", "business", b.id, {"contact_id": str(contact.id), "draft": True})
    await db.commit()
    return await _item(db, d, b)


@router.post("/drafts/{draft_id}/skip", response_model=QueueItem, dependencies=[require_role(Role.ANALYST)])
async def skip_draft(draft_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> QueueItem:
    d, b = await _own(db, p.workspace_id, draft_id)
    if d.status not in EDITABLE:
        raise Conflict("This email was already sent or skipped", code="not_editable")
    d.status, d.send_after = svc.SKIPPED, None
    await db.commit()
    return await _item(db, d, b)


@router.post("/drafts/{draft_id}/cancel", response_model=QueueItem, dependencies=[require_role(Role.ANALYST)])
async def cancel_draft(draft_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> QueueItem:
    """Stop an approved email before it goes out: it goes back to review."""
    d, b = await _own(db, p.workspace_id, draft_id)
    if d.status != svc.APPROVED:
        raise Conflict("Only a scheduled email can be cancelled", code="not_scheduled")
    d.status, d.send_after = svc.PENDING, None
    await db.commit()
    return await _item(db, d, b)


@router.post("/drafts/{draft_id}/restore", response_model=QueueItem, dependencies=[require_role(Role.ANALYST)])
async def restore_draft(draft_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> QueueItem:
    d, b = await _own(db, p.workspace_id, draft_id)
    if d.status != svc.SKIPPED:
        raise Conflict("Only a skipped email can be restored", code="not_skipped")
    d.status, d.error = svc.PENDING, None
    await db.commit()
    return await _item(db, d, b)


@router.post("/drafts/{draft_id}/regenerate", response_model=QueueItem, dependencies=[require_role(Role.ANALYST)])
async def regenerate_draft(draft_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> QueueItem:
    """Write this email again (the workspace's style may have changed since)."""
    d, b = await _own(db, p.workspace_id, draft_id)
    if d.status not in EDITABLE:
        raise Conflict("This email was already sent or skipped", code="not_editable")
    template_id = None
    if d.campaign_id:
        campaign = await db.get(Campaign, d.campaign_id)
        template_id = (campaign.outreach or {}).get("template_id") if campaign else None
    fresh = await pitch_svc.generate_draft(
        db, b, author_id=p.user.id, sender_fallback=p.user.full_name, language=d.language, template_id=template_id
    )
    for field in (
        "short_intro", "email_subject", "email_body", "whatsapp_message", "follow_up", "proposal_summary",
        "original_subject", "original_body", "provider", "template_id", "tone", "length", "service",
    ):
        setattr(d, field, getattr(fresh, field))
    d.cost_usd = (d.cost_usd or 0) + (fresh.cost_usd or 0)
    await db.delete(fresh)
    await db.commit()
    return await _item(db, d, b)


@router.post("/drafts/bulk", response_model=BulkOut, dependencies=[require_role(Role.ANALYST)])
async def bulk_drafts(body: BulkIn, p: CurrentPrincipal, db: DB) -> BulkOut:
    """Approve (queue for sending, a few a minute) or skip several emails at once."""
    if body.action == "approve" and not mail.can_auto_send(await mail.stored(db, p.workspace_id)):
        raise Conflict(
            "Connect your mailbox and send a test message before approving several emails",
            code="mailbox_not_verified",
        )
    rows = (
        await db.scalars(
            select(OutreachDraft)
            .join(Business, Business.id == OutreachDraft.business_id)
            .where(
                OutreachDraft.id.in_(body.ids),
                Business.workspace_id == p.workspace_id,
                OutreachDraft.status.in_((svc.PENDING, svc.FAILED)),
            )
            .with_for_update(of=OutreachDraft)
        )
    ).all()
    now = datetime.now(UTC)
    changed = 0
    for d in rows:
        if body.action == "approve":
            if d.contact_id is None:
                continue
            d.status, d.send_after, d.approved_by, d.error = svc.APPROVED, now, p.user.id, None
        else:
            d.status, d.send_after = svc.SKIPPED, None
        changed += 1
    await audit(db, p, f"outreach.bulk_{body.action}", "workspace", p.workspace_id, {"count": changed})
    await db.commit()
    return BulkOut(changed=changed)


@router.post("/drafts/approve-all", response_model=BulkOut, dependencies=[require_role(Role.ANALYST)])
async def approve_all(p: CurrentPrincipal, db: DB, campaign_id: uuid.UUID | None = None) -> BulkOut:
    """Approve every email waiting for review (optionally one campaign's)."""
    q = (
        select(OutreachDraft.id)
        .join(Business, Business.id == OutreachDraft.business_id)
        .where(Business.workspace_id == p.workspace_id, OutreachDraft.status == svc.PENDING)
        .limit(200)
    )
    if campaign_id is not None:
        q = q.where(OutreachDraft.campaign_id == campaign_id)
    ids = list((await db.scalars(q)).all())
    if not ids:
        return BulkOut(changed=0)
    return await bulk_drafts(BulkIn(ids=ids, action="approve"), p, db)


@router.delete("/drafts/{draft_id}", response_model=Message, dependencies=[require_role(Role.ANALYST)])
async def delete_draft(draft_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Message:
    d, _ = await _own(db, p.workspace_id, draft_id)
    if d.status == svc.SENT:
        raise Conflict("A sent email stays in the record", code="sent")
    if d.status == svc.SENDING:
        raise Conflict("This email is being sent", code="not_editable")
    await db.delete(d)
    await db.commit()
    return Message(message="Draft deleted")
