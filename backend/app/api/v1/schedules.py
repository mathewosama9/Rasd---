"""Recurring campaigns (services/schedules.py): set a campaign to repeat weekly or monthly, list the workspace's
schedules, and reactivate one after topping up. Analysts and up change schedules; viewers only see them."""

import uuid

from fastapi import APIRouter
from sqlalchemy import select

from app.api.deps import DB, CurrentPrincipal, SuperPrincipal, audit, require_role
from app.models import Campaign, CampaignSchedule
from app.models.enums import Role
from app.schemas.common import Message
from app.schemas.schedule import CycleOut, ScheduleIn, ScheduleOut, ScheduleSummary
from app.services import campaigns as campaign_svc
from app.services import schedules as svc

router = APIRouter(tags=["schedules"])


async def schedule_out(db: DB, s: CampaignSchedule, template: Campaign | None = None) -> ScheduleOut:
    template = template or await db.get(Campaign, s.template_campaign_id)
    last = await db.get(Campaign, s.last_campaign_id) if s.last_campaign_id else None
    cycle = None
    if last is not None and last.deleted_at is None:
        cycle = CycleOut(id=last.id, name=last.name, status=last.status, created_at=last.created_at,
                         new_clients=await svc.new_clients(db, last.id),
                         credits_used=await svc.credits_used(db, last.id))
    return ScheduleOut(
        id=s.id,
        campaign_id=s.template_campaign_id,
        campaign_name=template.name if template else "",
        frequency=s.frequency,
        active=s.active,
        next_run_at=s.next_run_at,
        paused_reason=s.paused_reason,
        paused_at=s.paused_at,
        last_run_at=s.last_run_at,
        last_cycle=cycle,
        created_at=s.created_at,
    )


@router.get("/campaigns/{campaign_id}/schedule", response_model=ScheduleOut | None)
async def get_schedule(campaign_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> ScheduleOut | None:
    c = await campaign_svc.get_campaign(db, p.workspace_id, campaign_id)
    s = await svc.for_campaign(db, c.id)
    return await schedule_out(db, s, c) if s else None


@router.put("/campaigns/{campaign_id}/schedule", response_model=ScheduleOut,
            dependencies=[require_role(Role.ANALYST)])
async def put_schedule(campaign_id: uuid.UUID, body: ScheduleIn, p: CurrentPrincipal, db: DB) -> ScheduleOut:
    c = await campaign_svc.get_campaign(db, p.workspace_id, campaign_id)
    existed = await svc.for_campaign(db, c.id) is not None
    s = await svc.upsert(db, c, p.user.id, body.frequency, body.active, body.next_run_at)
    await audit(db, p, "schedule.updated" if existed else "schedule.created", "campaign_schedule", s.id,
                {"campaign_id": str(c.id), "frequency": s.frequency, "active": s.active,
                 "next_run_at": s.next_run_at.isoformat()})
    await db.commit()
    await db.refresh(s)
    return await schedule_out(db, s, c)


@router.delete("/campaigns/{campaign_id}/schedule", response_model=Message,
               dependencies=[require_role(Role.ANALYST)])
async def delete_schedule(campaign_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Message:
    c = await campaign_svc.get_campaign(db, p.workspace_id, campaign_id)
    s = await svc.for_campaign(db, c.id)
    if s is not None:
        await audit(db, p, "schedule.deleted", "campaign_schedule", s.id, {"campaign_id": str(c.id)})
        await db.delete(s)
        await db.commit()
    return Message(message="Schedule removed; finished cycles are kept")


@router.get("/schedules", response_model=list[ScheduleOut])
async def list_schedules(p: CurrentPrincipal, db: DB) -> list[ScheduleOut]:
    stmt = (
        select(CampaignSchedule, Campaign)
        .join(Campaign, Campaign.id == CampaignSchedule.template_campaign_id)
        .where(CampaignSchedule.workspace_id == p.workspace_id, Campaign.deleted_at.is_(None))
        .order_by(CampaignSchedule.active.desc(), CampaignSchedule.next_run_at)
    )
    if p.via == "telegram" and p.telegram_account:  # the bot lists the chat's own searches, like /campaigns
        stmt = stmt.where(Campaign.created_by == p.user.id)
    rows = (await db.execute(stmt)).all()
    return [await schedule_out(db, s, c) for s, c in rows]


@router.post("/schedules/{schedule_id}/resume", response_model=ScheduleOut,
             dependencies=[require_role(Role.ANALYST)])
async def resume_schedule(schedule_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> ScheduleOut:
    """"Reactivate": checks credits (and the trial) first; never happens on its own after a top-up."""
    s = await svc.get(db, p.workspace_id, schedule_id)
    await svc.resume(db, s)
    await audit(db, p, "schedule.resumed", "campaign_schedule", s.id, {"campaign_id": str(s.template_campaign_id)})
    await db.commit()
    await db.refresh(s)
    return await schedule_out(db, s)


@router.get("/admin/schedules/summary", response_model=ScheduleSummary, tags=["admin"])
async def schedules_summary(p: SuperPrincipal, db: DB) -> ScheduleSummary:
    return ScheduleSummary(**await svc.summary(db))
