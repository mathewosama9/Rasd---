"""Outreach: log a WhatsApp message, reply or call; send one email from the customer's own mailbox; follow-ups due;
and the sending-mailbox settings. Nothing is ever sent in bulk or automatically."""

import uuid
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, EmailStr, Field

from app.api.deps import DB, CurrentPrincipal, audit, require_role
from app.core.errors import AppError
from app.core.ratelimit import enforce
from app.models.enums import ContactType, Role
from app.schemas.common import Message, Page
from app.schemas.lead import ActivityOut, LeadRow
from app.services import outreach as svc
from app.services import outreach_mail as mail
from app.services import webhooks as webhook_svc
from app.services.leads import LeadFilters, get_business, paged_leads
from app.services.suppression import business_is_suppressed, contact_is_suppressed, suppression_sets

lead_router = APIRouter(prefix="/leads", tags=["outreach"])
router = APIRouter(prefix="/outreach", tags=["outreach"])

FollowUpDays = Field(default=None, ge=0, le=365)


class LogIn(BaseModel):
    type: Literal["sent_whatsapp", "replied", "call"]
    contact_id: uuid.UUID | None = None
    draft_id: uuid.UUID | None = None
    # Days until the follow-up. Omitted: 3 days after a message or call, none after a reply. 0 = no follow-up.
    follow_up_days: int | None = FollowUpDays


class EmailIn(BaseModel):
    contact_id: uuid.UUID
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=20_000)
    draft_id: uuid.UUID | None = None
    follow_up_days: int | None = FollowUpDays


class OutreachOut(BaseModel):
    activity: ActivityOut
    crm_status: str
    follow_up_at: str | None
    last_contacted_at: str | None


class MailboxIn(BaseModel):
    host: str = Field(min_length=3, max_length=253, pattern=r"^[A-Za-z0-9.-]+$")
    port: int = Field(ge=1, le=65535)
    security: Literal["ssl", "starttls", "none"] = "starttls"
    username: str = Field(default="", max_length=320, pattern=r"^[^\x00-\x1f\x7f]*$")
    password: str = Field(default="", max_length=500)  # empty: keep the saved password
    # No line breaks or control characters: the name goes into the From header.
    from_name: str = Field(default="", max_length=120, pattern=r"^[^\x00-\x1f\x7f]*$")
    from_email: EmailStr


class MailboxOut(BaseModel):
    connected: bool
    host: str
    port: int
    security: str
    username: str
    from_name: str
    from_email: str
    password_set: bool


def _out(activity, business) -> OutreachOut:  # noqa: ANN001
    return OutreachOut(
        activity=ActivityOut.model_validate(activity),
        crm_status=business.crm_status,
        follow_up_at=business.follow_up_at.isoformat() if business.follow_up_at else None,
        last_contacted_at=business.last_contacted_at.isoformat() if business.last_contacted_at else None,
    )


async def _emit(db, b, old_status: str, kind: str, payload: dict) -> None:  # noqa: ANN001
    """The workspace's integrations: outreach.sent for a message, then the status move it caused (if any)."""
    if kind in (svc.SENT_WHATSAPP, svc.SENT_EMAIL):
        extra = {"channel": payload["channel"], "to": payload.get("to")}
        if payload.get("subject"):
            extra["subject"] = payload["subject"]
        await webhook_svc.emit_lead(db, b, webhook_svc.OUTREACH_SENT, extra)
    await webhook_svc.status_changed(db, b, old_status, b.crm_status, "outreach")


def _refuse(message: str, code: str) -> AppError:
    return svc.OutreachRefused(message, code=code)


@lead_router.post("/{lead_id}/outreach/log", response_model=OutreachOut, status_code=201,
                  dependencies=[require_role(Role.ANALYST)])
async def log_outreach(lead_id: uuid.UUID, body: LogIn, p: CurrentPrincipal, db: DB) -> OutreachOut:
    """Record a WhatsApp message the customer opened, a reply, or a call (the customer did it, we log it)."""
    b = await get_business(db, p.workspace_id, lead_id)
    sets = await suppression_sets(db, p.workspace_id)
    contact = await svc.contact_of(db, b, body.contact_id)
    await svc.draft_of(db, b, body.draft_id)
    if body.type != svc.REPLIED:  # a reply from a lead is always worth recording
        if business_is_suppressed(b, sets):
            raise _refuse("This lead is marked Do Not Contact", "do_not_contact")
        if contact and (contact.is_suppressed or contact_is_suppressed(contact.type, contact.normalized_value, sets)):
            raise _refuse("This contact is on the suppression list", "suppressed")
    channel = {"sent_whatsapp": "whatsapp", "call": "phone", "replied": None}[body.type]
    payload = {
        "channel": channel,
        "contact_id": str(contact.id) if contact else None,
        "draft_id": str(body.draft_id) if body.draft_id else None,
        "to": contact.value if contact else None,
    }
    days = body.follow_up_days
    if days is None:
        days = None if body.type == svc.REPLIED else svc.DEFAULT_FOLLOW_UP_DAYS
    old_status = b.crm_status
    activity = svc.record(db, b, p.user.id, body.type, payload, follow_up_days=days)
    await _emit(db, b, old_status, body.type, payload)
    await db.commit()
    await db.refresh(activity)
    return _out(activity, b)


@lead_router.post("/{lead_id}/outreach/email", response_model=OutreachOut, status_code=201,
                  dependencies=[require_role(Role.ANALYST)])
async def send_outreach_email(lead_id: uuid.UUID, body: EmailIn, p: CurrentPrincipal, db: DB) -> OutreachOut:
    """Send one email to one contact of this lead from the workspace's own mailbox, then record it."""
    b = await get_business(db, p.workspace_id, lead_id)
    contact = await svc.contact_of(db, b, body.contact_id)
    await svc.draft_of(db, b, body.draft_id)
    sets = await suppression_sets(db, p.workspace_id)
    if business_is_suppressed(b, sets):
        raise _refuse("This lead is marked Do Not Contact", "do_not_contact")
    is_email = contact.type == ContactType.EMAIL or (contact.type == ContactType.PERSON and "@" in contact.value)
    if not is_email or mail.safe_address(contact.value) is None:
        raise _refuse("This contact is not an email address", "not_email")
    if contact.is_suppressed or contact_is_suppressed(ContactType.EMAIL, contact.normalized_value, sets):
        raise _refuse("This contact is on the suppression list", "suppressed")
    if contact.verification_status == "invalid":
        raise _refuse("This email address was marked invalid", "invalid_contact")
    creds = await mail.stored(db, p.workspace_id)
    if not mail.connected(creds):
        raise mail.NoMailbox()
    await mail.check_limits(db, p.workspace_id)
    text = mail.with_opt_out(body.body)
    payload = {
        "channel": "email",
        "contact_id": str(contact.id),
        "draft_id": str(body.draft_id) if body.draft_id else None,
        "to": contact.value,
        "subject": body.subject,
        "message_id": None,
    }
    try:
        cfg = await mail.smtp_config(creds)
        payload["message_id"] = await mail.send(cfg, contact.value, body.subject, text)
    except mail.SendFailed as exc:
        svc.record(db, b, p.user.id, svc.EMAIL_FAILED, {**payload, "reason": exc.reason})
        await db.commit()
        raise
    days = svc.DEFAULT_FOLLOW_UP_DAYS if body.follow_up_days is None else body.follow_up_days
    old_status = b.crm_status
    activity = svc.record(db, b, p.user.id, svc.SENT_EMAIL, payload, follow_up_days=days)
    await _emit(db, b, old_status, svc.SENT_EMAIL, payload)
    await audit(db, p, "outreach.email_sent", "business", b.id, {"contact_id": str(contact.id)})
    await db.commit()
    await db.refresh(activity)
    return _out(activity, b)


@router.get("/follow-ups", response_model=Page[LeadRow])
async def follow_ups(
    p: CurrentPrincipal, db: DB, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=200)
) -> Page[LeadRow]:
    """This workspace's leads whose follow-up date has come (oldest first), while the conversation is open."""
    rows, total = await paged_leads(
        db, p.workspace_id, LeadFilters(follow_up_due=True), page=page, page_size=page_size,
        sort="follow_up_at", order="asc",
    )
    return Page(
        items=[LeadRow(**{k: v for k, v in r.items() if not k.startswith("_")}) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


# ---------------------------------------------------------------- the sending mailbox


@router.get("/mailbox", response_model=MailboxOut)
async def get_mailbox(p: CurrentPrincipal, db: DB) -> MailboxOut:
    return MailboxOut(**mail.public_view(await mail.stored(db, p.workspace_id)))


@router.put("/mailbox", response_model=MailboxOut, dependencies=[require_role(Role.ADMIN)])
async def put_mailbox(body: MailboxIn, p: CurrentPrincipal, db: DB) -> MailboxOut:
    if body.port not in mail.PORTS:
        raise AppError("Use an SMTP port: 465, 587, 25 or 2525", code="smtp_port", status_code=422)
    creds = await mail.save(db, p.workspace_id, body.model_dump())
    await audit(db, p, "outreach.mailbox_saved", "workspace", p.workspace_id, {"host": body.host})
    await db.commit()
    return MailboxOut(**mail.public_view(creds))


@router.delete("/mailbox", response_model=MailboxOut, dependencies=[require_role(Role.ADMIN)])
async def delete_mailbox(p: CurrentPrincipal, db: DB) -> MailboxOut:
    await mail.disconnect(db, p.workspace_id)
    await audit(db, p, "outreach.mailbox_removed", "workspace", p.workspace_id)
    await db.commit()
    return MailboxOut(**mail.public_view({}))


@router.post("/mailbox/test", response_model=Message, dependencies=[require_role(Role.ADMIN)])
async def test_mailbox(p: CurrentPrincipal, db: DB) -> Message:
    """Send a short test message from the saved mailbox to the signed-in user's own address."""
    creds = await mail.stored(db, p.workspace_id)
    if not mail.connected(creds):
        raise mail.NoMailbox()
    await enforce(f"outreach:test:{p.workspace_id}", 5, 3600)
    cfg = await mail.smtp_config(creds)
    ar = p.user.locale == "ar"
    subject = "رسالة تجريبية من رصد" if ar else "Rasd test email"
    text = (
        "وصلتك هذه الرسالة من بريدك أنت، فالإعدادات صحيحة ويمكنك مراسلة عملائك منه."
        if ar
        else "This message came from your own mailbox, so the settings work and you can email your leads from it."
    )
    await mail.send(cfg, p.user.email, subject, text)
    return Message(message="Test email sent")
