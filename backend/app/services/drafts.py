"""Outreach emails from first draft to sent: one place that sends an email, the review queue, and automatic sending.

A campaign's outreach mode (Campaign.outreach["mode"]) decides what happens when it delivers a lead:
- "off": nothing.
- "review": a draft is written for the lead's best address and waits for the customer ("pending_review").
- "auto": the draft is approved at once and joins the queue after a short window to cancel it.

Every approval goes through `submit`, which puts the email in the workspace's queue; only a lead who already replied
gets it at once. The queue (`send_due`, once a minute) lets one email out at a time, oldest approval first, with a
random pause between two, in the client's office hours unless the workspace chose any time, and within a daily number
that grows week by week (services/send_window.py). Nothing has a fixed time: the next email is chosen when the pause
ends, so a cancelled email or a country that is closed never holds the others up; `forecast` estimates the times shown.

Sending always goes through `send_email`: the suppression list, the daily and per-minute limits, the opt-out line and
the outreach.sent webhook apply the same way to the queue and to an immediate reply. Only a mailbox whose test message
went through is used, and the queue stops (keeping every draft) if the mailbox refuses our login. It claims a draft
("sending", committed) before talking to the mailbox, so an error or a dead worker after the message left can never
send it a second time: the draft ends "failed" (unconfirmed) for the customer to check.
"""

import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.ratelimit import TooManyRequests
from app.models import Business, BusinessContact, Campaign, OutreachActivity, OutreachDraft, User, Workspace
from app.models.enums import CampaignStatus, ContactType, CrmStatus
from app.research.enrichment.email_check import domain_accepts_mail
from app.services import outreach as svc
from app.services import outreach_mail as mail
from app.services import pitch as pitch_svc
from app.services import send_window
from app.services import webhooks as webhook_svc
from app.services.suppression import business_is_suppressed, contact_is_suppressed, suppression_sets

log = logging.getLogger(__name__)

OFF, REVIEW, AUTO = "off", "review", "auto"
MODES = (OFF, REVIEW, AUTO)

DRAFT, PENDING, APPROVED, SENT, FAILED, SKIPPED = "draft", "pending_review", "approved", "sent", "failed", "skipped"
SENDING = "sending"  # claimed by the queue; shown to the customer with the approved ones
STATUSES = (DRAFT, PENDING, APPROVED, SENDING, SENT, FAILED, SKIPPED)
ACTIVE = (PENDING, APPROVED, SENDING)  # still on their way: a lead never gets a second one queued
QUEUED = (APPROVED, SENDING)
EDITABLE = (DRAFT, PENDING, APPROVED, FAILED)
UNCONFIRMED = "unconfirmed"  # the error of a draft that may or may not have left the mailbox
STUCK_AFTER = timedelta(minutes=10)  # "sending" for longer than this: the worker died

QUEUE_ORDER = (OutreachDraft.approved_at.nulls_last(), OutreachDraft.created_at, OutreachDraft.id)

CANCEL_WINDOW = timedelta(minutes=15)  # auto mode: time to cancel before an approved email joins the queue
IN_CONVERSATION = (CrmStatus.REPLIED, CrmStatus.MEETING_SCHEDULED)  # they expect an answer: never made to wait
# Refusals about the address: the draft ends "failed" so the customer can pick another one. Others: "skipped".
BAD_ADDRESS = ("not_email", "invalid_contact", "no_mail_server")


def mode_of(campaign: Campaign | None) -> str:
    m = ((campaign.outreach if campaign else None) or {}).get("mode")
    return m if m in MODES else OFF


async def emit(db: AsyncSession, b: Business, old_status: str, kind: str, payload: dict) -> None:
    """The workspace's integrations: outreach.sent for a message, then the status move it caused (if any)."""
    if kind in (svc.SENT_WHATSAPP, svc.SENT_EMAIL):
        extra = {"channel": payload["channel"], "to": payload.get("to")}
        if payload.get("subject"):
            extra["subject"] = payload["subject"]
        await webhook_svc.emit_lead(db, b, webhook_svc.OUTREACH_SENT, extra)
    await webhook_svc.status_changed(db, b, old_status, b.crm_status, "outreach")


def _refuse(message: str, code: str) -> svc.OutreachRefused:
    return svc.OutreachRefused(message, code=code)


async def check_recipient(
    db: AsyncSession, b: Business, contact: BusinessContact, mx: dict[str, bool | None] | None = None
) -> None:
    """Raise OutreachRefused when this lead or address must not get an email. `mx`: domains already looked up."""
    sets = await suppression_sets(db, b.workspace_id)
    if business_is_suppressed(b, sets):
        raise _refuse("This lead is marked Do Not Contact", "do_not_contact")
    is_email = contact.type == ContactType.EMAIL or (contact.type == ContactType.PERSON and "@" in contact.value)
    if not is_email or mail.safe_address(contact.value) is None:
        raise _refuse("This contact is not an email address", "not_email")
    if contact.is_suppressed or contact_is_suppressed(ContactType.EMAIL, contact.normalized_value, sets):
        raise _refuse("This contact is on the suppression list", "suppressed")
    if contact.verification_status == "invalid":
        raise _refuse("This email address was marked invalid", "invalid_contact")
    if get_settings().email_mx_check:
        # A failed lookup (None) is our problem, not the address's: only a clear "no mail server" refuses it.
        domain = contact.value.strip().rpartition("@")[2].lower()
        if await domain_accepts_mail(domain, {} if mx is None else mx) is False:
            raise _refuse("This address's domain has no mail server", "no_mail_server")


async def send_email(
    db: AsyncSession,
    b: Business,
    contact: BusinessContact,
    subject: str,
    body: str,
    *,
    user_id: uuid.UUID | None,
    draft: OutreachDraft | None = None,
    follow_up_days: int | None = None,
) -> OutreachActivity:
    """Send one email from the workspace's own mailbox and record it. On success nothing is committed (the caller
    commits, which also releases the workspace's send lock); a refused send is recorded and committed, then raised."""
    await check_recipient(db, b, contact)
    creds = await mail.stored(db, b.workspace_id)
    if not mail.connected(creds):
        raise mail.NoMailbox()
    await mail.check_limits(db, b.workspace_id)
    text = mail.with_opt_out(body)
    payload = {
        "channel": "email",
        "contact_id": str(contact.id),
        "draft_id": str(draft.id) if draft else None,
        "to": contact.value,
        "subject": subject,
        "message_id": None,
    }
    try:
        cfg = await mail.smtp_config(creds)
        payload["message_id"] = await mail.send(cfg, contact.value, subject, text)
    except mail.SendFailed as exc:
        svc.record(db, b, user_id, svc.EMAIL_FAILED, {**payload, "reason": exc.reason})
        if draft is not None and exc.reason != "auth":  # a login problem is the mailbox's, not this email's
            draft.status, draft.error = FAILED, exc.reason
        await db.commit()
        raise
    days = svc.DEFAULT_FOLLOW_UP_DAYS if follow_up_days is None else follow_up_days
    old_status = b.crm_status
    activity = svc.record(db, b, user_id, svc.SENT_EMAIL, payload, follow_up_days=days)
    await emit(db, b, old_status, svc.SENT_EMAIL, payload)
    if draft is not None:
        await pitch_svc.learn_from_edit(db, b.workspace_id, draft, subject, body, b.name)
        draft.email_subject, draft.email_body = subject, body
        draft.contact_id = contact.id
        draft.status, draft.sent_at, draft.error = SENT, datetime.now(UTC), None
    return activity


# ---------------------------------------------------------------- approving: into the queue


def _enqueue(draft: OutreachDraft, user_id: uuid.UUID | None, *, wait: timedelta = timedelta(0)) -> None:
    now = datetime.now(UTC)
    draft.status, draft.error = APPROVED, None
    draft.approved_by, draft.approved_at, draft.send_after = user_id, now, now + wait


def take_out(draft: OutreachDraft, status: str, error: str | None = None) -> None:
    """Move a draft to a status outside the queue."""
    draft.status, draft.error = status, error
    draft.approved_at = draft.send_after = None


def refused_status(code: str | None) -> str:
    return FAILED if code in BAD_ADDRESS else SKIPPED


def new_draft(
    business_id: uuid.UUID, author_id: uuid.UUID, source: OutreachDraft | None, body: str
) -> OutreachDraft:
    """A row for an email written by hand on the lead page. What `source` holds besides the email (the WhatsApp
    message, the proposal summary...) comes along, because the lead page shows the newest draft."""
    kept = {
        k: getattr(source, k)
        for k in ("language", "tone", "length", "service", "short_intro", "whatsapp_message", "follow_up",
                  "proposal_summary")
    } if source else {"language": "ar" if mail.is_arabic(body) else "en", "tone": "professional", "length": "short"}
    return OutreachDraft(business_id=business_id, author_id=author_id, provider="manual", status=DRAFT, **kept)


async def submit(
    db: AsyncSession,
    b: Business,
    contact: BusinessContact,
    draft: OutreachDraft,
    *,
    user_id: uuid.UUID | None,
    may_send_now: bool = True,
    mx: dict[str, bool | None] | None = None,
) -> bool:
    """The customer approved this email: queue it, or send it now to a lead who already replied (unless
    `may_send_now` is off: many approvals at once always queue). Returns whether it was sent. The caller commits."""
    creds = await mail.stored(db, b.workspace_id)
    if not mail.connected(creds):
        raise mail.NoMailbox()
    if not mail.can_auto_send(creds):
        raise _refuse("Send a test message from your mailbox before approving emails", "mailbox_not_verified")
    # Two approvals for one lead wait for each other here, so the second one sees the first.
    await db.execute(select(Business.id).where(Business.id == b.id).with_for_update(key_share=True))
    if await db.scalar(
        select(OutreachDraft.id).where(OutreachDraft.business_id == b.id, OutreachDraft.status.in_(QUEUED)).limit(1)
    ):
        raise _refuse("An email to this lead is already in the queue", "already_queued")
    draft.contact_id = contact.id
    if may_send_now and b.crm_status in IN_CONVERSATION:
        draft.approved_by = user_id
        await send_email(
            db, b, contact, draft.email_subject, draft.email_body, user_id=user_id, draft=draft,
            follow_up_days=draft.follow_up_days,
        )
        return True
    await check_recipient(db, b, contact, mx)
    _enqueue(draft, user_id)
    return False


# ---------------------------------------------------------------- writing drafts for delivered leads


async def queue_for_lead(db: AsyncSession, campaign_id: uuid.UUID, business_id: uuid.UUID) -> str:
    """Write the draft for one lead a campaign just delivered. Returns what happened (for logs and tests):
    "queued", "off", "exists", "suppressed", "no_email" or "gone". Commits."""
    campaign = await db.get(Campaign, campaign_id)
    mode = mode_of(campaign)
    if mode == OFF:
        return "off"
    b = await db.get(Business, business_id)
    if b is None or b.deleted_at is not None or b.workspace_id != campaign.workspace_id:
        return "gone"
    if b.last_contacted_at is not None:  # the customer already reached out to this lead
        return "exists"
    existing = await db.scalar(
        select(func.count()).select_from(OutreachDraft).where(
            OutreachDraft.business_id == b.id,
            (OutreachDraft.status.in_(ACTIVE)) | (OutreachDraft.status == SENT),
        )
    )
    if existing:
        return "exists"
    sets = await suppression_sets(db, b.workspace_id)
    if business_is_suppressed(b, sets):
        return "suppressed"
    recipient = await pitch_svc.pick_recipient(db, b, sets)
    if recipient is None:
        return "no_email"
    creator = await db.get(User, campaign.created_by) if campaign.created_by else None
    draft = await pitch_svc.generate_draft(
        db, b, author_id=None, sender_fallback=creator.full_name if creator else None,
        language="ar", template_id=(campaign.outreach or {}).get("template_id"), campaign_id=campaign.id,
    )
    draft.contact_id = recipient.id
    if mode == AUTO:
        _enqueue(draft, campaign.created_by, wait=CANCEL_WINDOW)
    else:
        draft.status = PENDING
    await db.commit()
    return "queued"


WRITE_BATCH = 20
FINISHED = (CampaignStatus.COMPLETED, CampaignStatus.PARTIALLY_COMPLETED)


async def write_due(db: AsyncSession, limit: int = WRITE_BATCH) -> dict[str, int]:
    """One tick of the outreach writer: a draft for each delivered lead of a campaign whose outreach is on and that
    the writer has not seen yet (CampaignLead.outreach_state). Polled, like webhooks and notifications, so nothing
    is lost when a worker restarts, and switching a finished campaign to review also covers the leads it has."""
    from app.models import CampaignLead
    from app.research.delivery import DELIVERED

    mode = Campaign.outreach["mode"].as_string()
    rows = (
        await db.execute(
            select(CampaignLead.id, CampaignLead.campaign_id, CampaignLead.business_id)
            .join(Campaign, Campaign.id == CampaignLead.campaign_id)
            .where(
                CampaignLead.delivery == DELIVERED,
                CampaignLead.outreach_state.is_(None),
                mode.in_((REVIEW, AUTO)),
                Campaign.deleted_at.is_(None),
            )
            .order_by(CampaignLead.score.desc().nulls_last())
            .limit(limit)
        )
    ).all()
    await db.commit()
    result: dict[str, int] = {}
    touched: set[uuid.UUID] = set()
    for lead_id, campaign_id, business_id in rows:
        try:
            outcome = await queue_for_lead(db, campaign_id, business_id)
        except Exception:  # noqa: BLE001 - one lead's failure must not block the rest; it is not retried
            log.exception("writing an outreach draft failed", extra={"campaign_lead_id": str(lead_id)})
            await db.rollback()
            outcome = "error"
        await db.execute(update(CampaignLead).where(CampaignLead.id == lead_id).values(outreach_state=outcome[:16]))
        await db.commit()
        result[outcome] = result.get(outcome, 0) + 1
        touched.add(campaign_id)
    # Campaigns that finished after their last draft was written are told here (recent ones only).
    since = datetime.now(UTC) - timedelta(days=2)
    finished = (
        await db.scalars(
            select(Campaign.id).where(
                mode == REVIEW, Campaign.status.in_(FINISHED), Campaign.completed_at >= since,
                Campaign.deleted_at.is_(None),
            )
        )
    ).all()
    for campaign_id in touched | set(finished):
        await _maybe_notify(db, campaign_id)
    return result


async def _maybe_notify(db: AsyncSession, campaign_id: uuid.UUID) -> None:
    """Tell the customer once, when a finished review-mode campaign has all its drafts written."""
    from app.models import CampaignLead
    from app.research.delivery import DELIVERED

    campaign = await db.get(Campaign, campaign_id)
    if campaign is None or campaign.status not in FINISHED or (campaign.outreach or {}).get("notified"):
        return
    left = await db.scalar(
        select(func.count()).select_from(CampaignLead).where(
            CampaignLead.campaign_id == campaign_id,
            CampaignLead.delivery == DELIVERED,
            CampaignLead.outreach_state.is_(None),
        )
    )
    if left:
        return
    campaign.outreach = {**(campaign.outreach or {}), "notified": True}
    await notify_review_ready(db, campaign)
    await db.commit()


async def counts(db: AsyncSession, workspace_id: uuid.UUID, campaign_id: uuid.UUID | None = None) -> dict[str, int]:
    """Drafts per status in the review queue (hand-written "draft" rows are not part of it)."""
    q = (
        select(OutreachDraft.status, func.count())
        .join(Business, Business.id == OutreachDraft.business_id)
        .where(Business.workspace_id == workspace_id, OutreachDraft.status != DRAFT)
        .group_by(OutreachDraft.status)
    )
    if campaign_id is not None:
        q = q.where(OutreachDraft.campaign_id == campaign_id)
    out = dict.fromkeys((PENDING, APPROVED, SENT, FAILED, SKIPPED), 0)
    for status, n in (await db.execute(q)).all():
        out[APPROVED if status == SENDING else status] += n
    return out


async def notify_review_ready(db: AsyncSession, campaign: Campaign) -> None:
    """Once a campaign in review mode finishes: tell its creator how many emails wait. Caller commits."""
    if mode_of(campaign) != REVIEW:
        return
    waiting = (await counts(db, campaign.workspace_id, campaign.id))[PENDING]
    if not waiting:
        return
    from app.services.notify.dispatcher import notify

    creator = await db.get(User, campaign.created_by) if campaign.created_by else None
    target = {"users": [creator]} if creator else {"workspace_id": campaign.workspace_id}
    await notify(
        db, "outreach_review_ready", **target, params={"name": campaign.name, "n": waiting},
        link=f"/app/outreach?campaign_id={campaign.id}",
    )


# ---------------------------------------------------------------- the queue


@dataclass(frozen=True)
class _Waiting:
    id: uuid.UUID
    send_after: datetime
    country: str | None  # whose office hours apply


async def _waiting(db: AsyncSession, workspace_id: uuid.UUID) -> list[_Waiting]:
    """The workspace's queue in sending order."""
    rows = await db.execute(
        select(OutreachDraft.id, OutreachDraft.send_after, Business.country, Campaign.country)
        .join(Business, Business.id == OutreachDraft.business_id)
        .outerjoin(Campaign, Campaign.id == OutreachDraft.campaign_id)
        .where(Business.workspace_id == workspace_id, OutreachDraft.status == APPROVED)
        .order_by(*QUEUE_ORDER)
    )
    return [
        _Waiting(id_, send_after or datetime.min.replace(tzinfo=UTC), send_window.known_country(lead, campaign))
        for id_, send_after, lead, campaign in rows.all()
    ]


def _first_ready(queue: Iterable[_Waiting], hours: str, at: datetime) -> _Waiting | None:
    """The oldest approval that may leave at `at`: its cancel window has passed and its country is open."""
    is_open: dict[str | None, bool] = {}
    for w in queue:
        if w.country not in is_open:
            is_open[w.country] = send_window.is_open(hours, w.country, at)
        if is_open[w.country] and w.send_after <= at:
            return w
    return None


async def _next_due(
    db: AsyncSession, workspace_id: uuid.UUID, hours: str, now: datetime
) -> OutreachDraft | None:
    ready = _first_ready(await _waiting(db, workspace_id), hours, now)
    if ready is None:
        return None
    # None when the customer is changing it at this moment: the next tick looks again.
    return await db.scalar(
        select(OutreachDraft)
        .where(OutreachDraft.id == ready.id, OutreachDraft.status == APPROVED)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )


async def queue_limit(db: AsyncSession, workspace_id: uuid.UUID, now: datetime | None = None) -> int:
    """How many emails the queue may bring today's total to."""
    return send_window.daily_quota(
        await mail.first_sent(db, workspace_id), await mail.daily_limit(db), now or datetime.now(UTC)
    )


async def forecast(db: AsyncSession, workspace_id: uuid.UUID, now: datetime | None = None) -> dict[uuid.UUID, datetime]:
    """About when each queued email will leave, by playing the queue forward with the average pause. Empty while the
    mailbox cannot send."""
    now = now or datetime.now(UTC)
    limit = await mail.daily_limit(db)
    if limit <= 0 or not mail.can_auto_send(await mail.stored(db, workspace_id)):
        return {}
    ws = await db.get(Workspace, workspace_id, populate_existing=True)
    queue = await _waiting(db, workspace_id)
    first = await mail.first_sent(db, workspace_id) or now
    sent, at = await mail.sent_today(db, workspace_id, now), max(now, ws.outreach_next_at or now)
    if at.date() != now.date():
        sent = 0
    gap = send_window.average_gap(ws.outreach_hours)
    times: dict[uuid.UUID, datetime] = {}
    while queue:
        if sent >= send_window.daily_quota(first, limit, at):
            later = _next_day(at)
        elif ready := _first_ready(queue, ws.outreach_hours, at):
            times[ready.id] = at
            queue.remove(ready)
            sent, later = sent + 1, at + gap
        else:
            later = min(send_window.next_open(ws.outreach_hours, w.country, max(at, w.send_after)) for w in queue)
        if later.date() != at.date():
            sent = 0
        at = later
    return times


def _next_day(at: datetime) -> datetime:
    return (at + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)  # UTC, like the daily count


async def _set_next(db: AsyncSession, workspace_id: uuid.UUID, at: datetime | None) -> None:
    await db.execute(
        update(Workspace).where(Workspace.id == workspace_id).values(outreach_next_at=at).execution_options(
            synchronize_session=False
        )
    )


async def _release(db: AsyncSession, draft_id: uuid.UUID, status: str, error: str | None = None) -> bool:
    """Move a claimed draft on; False when it is no longer claimed. The caller commits."""
    result = await db.execute(
        update(OutreachDraft)
        .where(OutreachDraft.id == draft_id, OutreachDraft.status == SENDING)
        .values(status=status, error=error)
        .execution_options(synchronize_session=False)
    )
    return bool(result.rowcount)


async def _unconfirmed(db: AsyncSession, draft_id: uuid.UUID) -> None:
    """The send broke off and the message may have left: never sent again by itself, and counted in the daily limit."""
    if await _release(db, draft_id, FAILED, UNCONFIRMED):
        draft = await db.get(OutreachDraft, draft_id, populate_existing=True)
        b = await db.get(Business, draft.business_id)
        contact = await db.get(BusinessContact, draft.contact_id) if draft.contact_id else None
        svc.record(db, b, draft.approved_by, svc.EMAIL_FAILED, {
            "channel": "email",
            "contact_id": str(contact.id) if contact else None,
            "draft_id": str(draft_id),
            "to": contact.value if contact else None,
            "subject": draft.email_subject,
            "message_id": None,
            "reason": UNCONFIRMED,
        })
    await db.commit()


async def _settle_stuck(db: AsyncSession) -> None:
    """Drafts whose worker died in the middle of a send."""
    ids = (
        await db.scalars(
            select(OutreachDraft.id).where(
                OutreachDraft.status == SENDING, OutreachDraft.updated_at < datetime.now(UTC) - STUCK_AFTER
            )
        )
    ).all()
    await db.commit()
    for draft_id in ids:
        await _unconfirmed(db, draft_id)


async def _send_one(db: AsyncSession, draft: OutreachDraft, next_at: datetime) -> str:
    """Send one queued email. `next_at` (when the following one may leave) is saved together with the claim, before
    the mailbox is contacted: a worker that dies in the middle cannot make two emails leave back to back."""
    draft_id = draft.id  # read before any rollback expires the objects
    b = await db.get(Business, draft.business_id)
    contact = await db.get(BusinessContact, draft.contact_id) if draft.contact_id else None
    if b is None or b.deleted_at is not None or contact is None:
        take_out(draft, SKIPPED, "gone")
        await db.commit()
        return "skipped"
    workspace_id = b.workspace_id
    draft.status = SENDING
    await _set_next(db, workspace_id, next_at)
    await db.commit()
    try:
        await send_email(
            db, b, contact, draft.email_subject, draft.email_body, user_id=draft.approved_by, draft=draft,
            follow_up_days=draft.follow_up_days,
        )
    except svc.OutreachRefused as exc:  # suppressed or invalidated since it was approved
        await db.rollback()
        await _release(db, draft_id, refused_status(exc.code), (exc.code or "refused")[:32])
        await db.commit()
        return "skipped"
    except mail.NoMailbox:  # disconnected since the tick began: it waits for a mailbox
        await db.rollback()
        await _release(db, draft_id, APPROVED)
        await db.commit()
        return "waiting"
    except mail.SendFailed as exc:  # already recorded and committed by send_email
        if exc.reason == "auth":
            await _release(db, draft_id, APPROVED)
            await mail.pause(db, workspace_id, "auth")
            from app.services.notify.dispatcher import notify

            await notify(db, "outreach_paused", workspace_id=workspace_id, link="/app/settings?tab=mailbox")
            await db.commit()
            return "paused"
        return "failed"
    except TooManyRequests as exc:
        await db.rollback()
        await _release(db, draft_id, APPROVED)
        await db.commit()
        return "daily_limit" if exc.code == "daily_limit" else "minute_limit"
    await db.commit()
    return "sent"


async def send_due(db: AsyncSession, now: datetime | None = None) -> dict[str, int]:
    """One tick of the queue: at most one email for each workspace, when its pause is over and today's number is not
    reached. Drafts stay approved (and wait) while a mailbox is missing, untested or paused, or while the platform
    admin has suspended the workspace."""
    now = now or datetime.now(UTC)
    await _settle_stuck(db)
    result = dict.fromkeys(
        ("sent", "failed", "skipped", "paused", "daily_limit", "minute_limit", "waiting", "resting", "closed"), 0
    )
    workspaces = (
        await db.scalars(
            select(Business.workspace_id)
            .join(OutreachDraft, OutreachDraft.business_id == Business.id)
            .where(OutreachDraft.status == APPROVED)
            .distinct()
        )
    ).all()
    await db.commit()
    for workspace_id in workspaces:
        result[await _tick(db, workspace_id, now)] += 1
        await db.commit()
    return result


async def _tick(db: AsyncSession, workspace_id: uuid.UUID, now: datetime) -> str:
    ws = await db.get(Workspace, workspace_id, populate_existing=True)
    if ws.suspended_at or ws.deleted_at or not mail.can_auto_send(await mail.stored(db, workspace_id)):
        return "waiting"
    hours = ws.outreach_hours
    if ws.outreach_next_at and ws.outreach_next_at > now:
        return "resting"
    if await mail.sent_today(db, workspace_id, now) >= await queue_limit(db, workspace_id, now):
        return "daily_limit"
    draft = await _next_due(db, workspace_id, hours, now)
    if draft is None:
        return "closed"
    draft_id = draft.id
    try:
        outcome = await _send_one(db, draft, now + send_window.random_gap(hours))
    except Exception:  # noqa: BLE001 - one broken draft must not stop the others
        log.exception("sending a queued email failed", extra={"draft_id": str(draft_id)})
        await db.rollback()
        await _unconfirmed(db, draft_id)
        outcome = "failed"
    if outcome not in ("sent", "failed"):  # nothing left the mailbox: no pause is due
        await _set_next(db, workspace_id, None)
    return outcome
