"""Recurring campaigns: a search repeated every week or month that brings new clients only.

`run_due` (Celery beat, every 15 minutes) starts the cycles that are due. Each cycle:
- is a copy of the template campaign (`duplicate_campaign`), made with that day's platform research settings;
- always runs with `exclude_duplicates` on, so clients the workspace already has are skipped;
- is charged by the delivery rule (`research/delivery.deliver`): one charge per new client delivered with a usable
  contact. Nothing here touches charging.

A schedule never stacks cycles (the previous one must have finished) and never restarts by itself: when credits or
the trial run out it pauses, the customer is told once, and they press resume after topping up.
"""

import calendar
import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, NotFound
from app.models import AuditLog, Campaign, CampaignLead, CampaignSchedule, User, Workspace
from app.models.enums import ACTIVE_STATUSES, CampaignStatus, Role
from app.models.schedule import FREQUENCIES, MONTHLY, WEEKLY
from app.services import campaigns as campaign_svc
from app.services import credits as credit_svc

log = logging.getLogger(__name__)

BATCH = 20
MAX_AHEAD = timedelta(days=366)
# The last cycle is still going: the next one waits for it (no stacking).
BUSY = {*ACTIVE_STATUSES, CampaignStatus.PAUSED, CampaignStatus.DRAFT}
# Why ensure_can_spend refused, as a pause reason the customer understands.
REASON_BY_CODE = {
    "insufficient_credits": "credits",
    "trial_expired": "trial",
    "email_unverified": "pending",
    "account_pending": "pending",
    "workspace_suspended": "suspended",
}
TOLD = ("credits", "trial")  # reasons the customer is notified about (schedule_paused); the others have their own


class ScheduleError(AppError):
    status_code = 409


# ---------------------------------------------------------------- dates


def next_after(when: datetime, frequency: str, anchor_day: int) -> datetime:
    """Weekly: seven days on. Monthly: the anchor day of the next month, or its last day when shorter
    (Jan 31 -> Feb 28/29 -> Mar 31)."""
    if frequency == WEEKLY:
        return when + timedelta(days=7)
    year, month = (when.year + 1, 1) if when.month == 12 else (when.year, when.month + 1)
    return when.replace(year=year, month=month, day=min(anchor_day, calendar.monthrange(year, month)[1]))


def following(when: datetime, frequency: str, anchor_day: int, now: datetime) -> datetime:
    """The first cycle date after `when` that is still ahead of `now` (a late run does not cause a burst)."""
    nxt = next_after(when, frequency, anchor_day)
    while nxt <= now:
        nxt = next_after(nxt, frequency, anchor_day)
    return nxt


# ---------------------------------------------------------------- rules


def ensure_schedulable(campaign: Campaign) -> None:
    """Demo searches are sample data, and an uploaded or pasted list has nothing new to find next time."""
    if campaign.is_demo:
        raise ScheduleError("Demo searches cannot repeat", code="not_schedulable")
    if any(s.provider_key in campaign_svc.USER_LIST_SOURCES for s in campaign.sources):
        raise ScheduleError("A search of your own list cannot repeat; repeat a search by place instead",
                            code="not_schedulable")


async def _workspace(db: AsyncSession, workspace_id: uuid.UUID) -> Workspace:
    ws = await db.get(Workspace, workspace_id, populate_existing=True)
    if ws is None:
        raise NotFound("Workspace not found")
    return ws


async def ensure_can_run(db: AsyncSession, workspace_id: uuid.UUID) -> None:
    """The same gate as starting a paid search: credits, an unexpired trial, an approved and active account."""
    await credit_svc.ensure_can_spend(db, await _workspace(db, workspace_id))


def _audit(db: AsyncSession, s: CampaignSchedule, action: str, data: dict | None = None,
           user_id: uuid.UUID | None = None, via: str = "system") -> None:
    db.add(AuditLog(workspace_id=s.workspace_id, user_id=user_id, action=action, entity_type="campaign_schedule",
                    entity_id=str(s.id), data={"campaign_id": str(s.template_campaign_id), **(data or {})}, via=via))


# ---------------------------------------------------------------- managing (API and bot)


async def for_campaign(db: AsyncSession, campaign_id: uuid.UUID) -> CampaignSchedule | None:
    return await db.scalar(select(CampaignSchedule).where(CampaignSchedule.template_campaign_id == campaign_id))


async def get(db: AsyncSession, workspace_id: uuid.UUID, schedule_id: uuid.UUID) -> CampaignSchedule:
    s = await db.get(CampaignSchedule, schedule_id)
    if s is None or s.workspace_id != workspace_id:
        raise NotFound("Schedule not found")
    return s


async def upsert(
    db: AsyncSession,
    campaign: Campaign,
    user_id: uuid.UUID,
    frequency: str,
    active: bool,
    next_run_at: datetime | None = None,
) -> CampaignSchedule:
    """Create or change the campaign's schedule (the caller audits and commits). Turning it on checks credits first,
    so a schedule that could not run is never shown as active."""
    if frequency not in FREQUENCIES:
        raise ScheduleError("Choose weekly or monthly", code="invalid_frequency", status_code=422)
    ensure_schedulable(campaign)
    now = datetime.now(UTC)
    if next_run_at is not None:
        next_run_at = next_run_at.replace(tzinfo=UTC) if next_run_at.tzinfo is None else next_run_at.astimezone(UTC)
        if next_run_at > now + MAX_AHEAD:
            raise ScheduleError("The next cycle must be within a year", code="invalid_date", status_code=422)
    s = await for_campaign(db, campaign.id)
    if s is None:
        start = next_run_at or next_after(now, frequency, now.day)
        s = CampaignSchedule(workspace_id=campaign.workspace_id, template_campaign_id=campaign.id,
                             created_by=user_id, frequency=frequency, anchor_day=start.day, next_run_at=start,
                             active=False, last_status=None)
        db.add(s)
    elif next_run_at is not None or frequency != s.frequency:
        start = next_run_at or next_after(s.last_run_at or now, frequency, (s.last_run_at or now).day)
        s.frequency, s.next_run_at, s.anchor_day = frequency, start, start.day
    if active and not s.active:
        await ensure_can_run(db, campaign.workspace_id)
        _resume_fields(s, now)
    elif not active and (s.active or s.paused_reason is None):
        s.active, s.paused_reason, s.paused_at = False, "manual", now
    await db.flush()
    return s


def _resume_fields(s: CampaignSchedule, now: datetime) -> None:
    s.active, s.paused_reason, s.paused_at = True, None, None
    if s.next_run_at < now:
        s.next_run_at = now  # overdue while paused: the next tick starts it, once


async def resume(db: AsyncSession, s: CampaignSchedule) -> CampaignSchedule:
    """The customer's "Reactivate": only with credits (and a live trial) again. Caller audits and commits."""
    template = await db.get(Campaign, s.template_campaign_id)
    if template is None or template.deleted_at is not None:
        raise NotFound("Campaign not found")
    await ensure_can_run(db, s.workspace_id)
    _resume_fields(s, datetime.now(UTC))
    await db.flush()
    return s


async def remove_for_campaign(db: AsyncSession, campaign: Campaign) -> bool:
    """The template campaign was deleted: its schedule goes with it (caller commits)."""
    s = await for_campaign(db, campaign.id)
    if s is None:
        return False
    _audit(db, s, "schedule.deleted", {"why": "campaign_deleted"})
    await db.delete(s)
    return True


async def new_clients(db: AsyncSession, campaign_id: uuid.UUID) -> int:
    """Clients this campaign found that the workspace did not have before."""
    return int(
        await db.scalar(
            select(func.count()).select_from(CampaignLead).where(
                CampaignLead.campaign_id == campaign_id,
                CampaignLead.pre_existing.is_(False),
                CampaignLead.delivery == "delivered",
            )
        )
        or 0
    )


async def credits_used(db: AsyncSession, campaign_id: uuid.UUID) -> int:
    return int(
        await db.scalar(
            select(func.coalesce(func.sum(CampaignLead.credits_charged), 0)).where(
                CampaignLead.campaign_id == campaign_id
            )
        )
        or 0
    )


# ---------------------------------------------------------------- the beat task


async def _pause(db: AsyncSession, s: CampaignSchedule, reason: str, template: Campaign | None) -> str:
    from app.services.notify.dispatcher import notify

    s.active, s.paused_reason, s.paused_at, s.last_status = False, reason, datetime.now(UTC), "paused"
    _audit(db, s, "schedule.paused", {"reason": reason})
    if reason in TOLD and template is not None:
        # Once: the schedule is inactive now, so later ticks never pick it up to tell them again.
        await notify(db, "schedule_paused", workspace_id=s.workspace_id, min_role=Role.ANALYST,
                     params={"name": template.name}, link=f"/app/campaigns/{template.id}")
    await db.commit()
    return "paused"


async def _pause_after_rollback(db: AsyncSession, schedule_id: uuid.UUID, reason: str, template_id: uuid.UUID) -> str:
    """The rollback dropped the row lock: take it again, and pause only if no other tick did meanwhile."""
    await db.rollback()
    s = await db.get(CampaignSchedule, schedule_id, with_for_update=True, populate_existing=True)
    if s is None or not s.active:
        await db.commit()
        return "paused"
    return await _pause(db, s, reason, await db.get(Campaign, template_id))


async def _claim(db: AsyncSession, seen: list[uuid.UUID]) -> CampaignSchedule | None:
    now = datetime.now(UTC)
    stmt = (
        select(CampaignSchedule)
        .where(CampaignSchedule.active.is_(True), CampaignSchedule.next_run_at <= now)
        .order_by(CampaignSchedule.next_run_at)
        .limit(1)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if seen:
        stmt = stmt.where(CampaignSchedule.id.not_in(seen))
    return await db.scalar(stmt)


async def run_one(db: AsyncSession, s: CampaignSchedule) -> str:
    """One due schedule, row-locked by the caller. Returns started | postponed | paused | stopped."""
    now = datetime.now(UTC)
    template = await db.get(Campaign, s.template_campaign_id, populate_existing=True)
    if template is None or template.deleted_at is not None:
        s.active, s.paused_reason, s.paused_at, s.last_status = False, "manual", now, "stopped"
        _audit(db, s, "schedule.stopped", {"why": "campaign_deleted"})
        await db.commit()
        return "stopped"
    if s.last_campaign_id:
        last = await db.get(Campaign, s.last_campaign_id, populate_existing=True)
        if last is not None and last.deleted_at is None and last.status in BUSY:
            if s.last_status != "postponed":  # audited once per wait, not every 15 minutes
                s.last_status = "postponed"
                _audit(db, s, "schedule.postponed", {"running": str(last.id)})
            await db.commit()
            return "postponed"
    creator = await db.get(User, s.created_by) if s.created_by else None
    if creator is not None and (not creator.is_active or creator.approval_status in ("pending", "rejected")):
        return await _pause(db, s, "pending", template)
    try:
        await ensure_can_run(db, s.workspace_id)
    except AppError as exc:
        return await _pause(db, s, REASON_BY_CODE.get(exc.code or "", "credits"), template)

    try:
        copy = await campaign_svc.duplicate_campaign(
            db, template, s.created_by, managed=not (creator is not None and creator.is_superuser)
        )
    except AppError as exc:
        if exc.code != "no_sources":
            raise
        return await _pause_after_rollback(db, s.id, "no_sources", template.id)
    # Already-known clients are never brought (or charged) again, whatever the platform default is.
    copy.settings = {**copy.settings, "exclude_duplicates": True}
    copy.schedule_id = s.id
    copy.origin = template.origin
    copy.telegram_chat_id = template.telegram_chat_id
    copy.name = f"{template.name} · {now:%Y-%m-%d}"[:200]
    s.last_campaign_id, s.last_run_at, s.last_status = copy.id, now, "started"
    s.next_run_at = following(s.next_run_at, s.frequency, s.anchor_day, now)
    _audit(db, s, "schedule.cycle_started", {"cycle_campaign_id": str(copy.id)})
    try:
        await campaign_svc.start_campaign(db, copy)  # its commit records the copy and the schedule's new dates
    except AppError as exc:
        if exc.code not in REASON_BY_CODE:
            raise
        return await _pause_after_rollback(db, s.id, REASON_BY_CODE[exc.code], template.id)
    return "started"


async def run_due(db: AsyncSession, limit: int = BATCH) -> dict[str, int]:
    """Start the cycles that are due, one schedule at a time. Each is claimed with SKIP LOCKED and its next date is
    moved on in the same commit that queues the cycle, so two ticks never start the same cycle twice."""
    counts = {"started": 0, "postponed": 0, "paused": 0, "stopped": 0, "failed": 0}
    seen: list[uuid.UUID] = []
    for _ in range(limit):
        s = await _claim(db, seen)
        if s is None:
            break
        schedule_id = s.id  # read now: a rollback expires the row's attributes
        seen.append(schedule_id)
        try:
            counts[await run_one(db, s)] += 1
        except Exception:  # noqa: BLE001 - one broken schedule must not stop the others; it is retried next tick
            await db.rollback()
            counts["failed"] += 1
            log.exception("schedule cycle failed", extra={"schedule_id": str(schedule_id)})
    if any(counts.values()):
        log.info("schedules", extra=counts)
    return counts


async def summary(db: AsyncSession) -> dict:
    """Admin → Jobs: how many schedules run, why the others stopped, and how many cycles are due today."""
    now = datetime.now(UTC)
    end = now.replace(hour=23, minute=59, second=59, microsecond=999999)
    active = await db.scalar(select(func.count()).where(CampaignSchedule.active.is_(True)))
    due = await db.scalar(
        select(func.count()).where(CampaignSchedule.active.is_(True), CampaignSchedule.next_run_at <= end)
    )
    paused = dict(
        (
            await db.execute(
                select(CampaignSchedule.paused_reason, func.count())
                .where(CampaignSchedule.active.is_(False))
                .group_by(CampaignSchedule.paused_reason)
            )
        ).all()
    )
    return {"active": int(active or 0), "due_today": int(due or 0),
            "paused": {str(k or "manual"): int(v) for k, v in paused.items()}}


__all__ = ["MONTHLY", "WEEKLY", "ScheduleError", "next_after", "run_due"]
