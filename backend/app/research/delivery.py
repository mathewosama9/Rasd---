"""What the client receives from a campaign: exactly the number of leads they asked for.

A campaign screens more businesses than it delivers. Each lead moves through these states
(`CampaignLead.delivery`):

- PENDING: discovered, not researched yet. Researched in order of `promise` (how good the listing looked).
- READY: researched and reachable (a usable phone, WhatsApp or email), not delivered yet: the reserve.
- NO_CONTACT: researched, nothing to reach it by. Never shown, never charged.
- DELIVERED: shown to the client and charged (once, see `credits_charged`).

Delivery is progressive: each researched, reachable lead is analysed and scored at once, and delivered on the
spot when it passes the quality bar (`lead.qualified`). Leads below the bar stay in reserve; the end of the run
tops up any shortfall from the best of them by score. The client only ever sees DELIVERED leads.
"""

import math
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Business, Campaign, CampaignLead, Workspace
from app.services import credits as credit_svc
from app.services import webhooks as webhook_svc

PENDING = "pending"
READY = "ready"
NO_CONTACT = "no_contact"
DELIVERED = "delivered"
# Researched further (analysis, scoring).
IN_PLAY = (READY, DELIVERED)

DEFAULT_COMPANIES_PER_TARGET = 2


def screening_size(count: int, per_target: int | None) -> int:
    """How many businesses discovery should keep for `count` delivered leads."""
    if count <= 0:
        return 0
    return min(count * max(1, int(per_target or DEFAULT_COMPANIES_PER_TARGET)), 1000)


def promise_score(group: Any, undecided: bool) -> float:
    """How promising a listing looks before anything is spent on it. Only facts the sources returned:
    a website, a published phone/email, social profiles, more than one source, and the Maps rating weighted by
    how many people rated it. Listings whose kind of business is still unproven come last."""
    items = list(getattr(group, "all", None) or [group.primary])
    score = 0.0
    if group.website_url:
        score += 3
    if group.phone or any(c.phone for c in items):
        score += 2
    if any(c.email for c in items):
        score += 2
    if any(c.social_urls for c in items):
        score += 1
    providers = {c.source_provider for c in items}
    score += 1.5 * max(0, len(providers) - 1)
    best = 0.0
    for c in items:
        raw = c.raw or {}
        try:
            rating, reviews = float(raw.get("rating") or 0), int(raw.get("reviews") or 0)
        except (TypeError, ValueError):
            continue
        if 0 < rating <= 5 and reviews > 0:
            best = max(best, (rating / 5) * min(math.log10(reviews + 1), 3) * 2)
    score += best
    if undecided:
        score -= 2
    return round(score, 3)


async def count_in(db: AsyncSession, campaign_id: uuid.UUID, *states: str) -> int:
    return int(
        await db.scalar(
            select(func.count()).where(CampaignLead.campaign_id == campaign_id, CampaignLead.delivery.in_(states))
        )
        or 0
    )


async def credits_per_lead(db: AsyncSession, campaign: Campaign, workspace: Workspace | None) -> int:
    """0 when the campaign is not metered (demo, exempt workspace or free contacts)."""
    if campaign.is_demo or workspace is None or workspace.billing_exempt:
        return 0
    return max(0, (await credit_svc.platform_settings(db)).credits_per_contact)


async def _deliver_one(db: AsyncSession, campaign: Campaign, per: int, lead_id: uuid.UUID) -> str:
    """Deliver one lead if it is still READY: "delivered", "skipped" or "no_credits".

    The lead row is locked first (skipping a row another worker or request is delivering), so concurrent
    deliveries can never charge the same lead twice.
    """
    row = (
        await db.execute(
            select(CampaignLead, Business)
            .join(Business, Business.id == CampaignLead.business_id)
            .where(CampaignLead.id == lead_id)
            .with_for_update(of=CampaignLead, skip_locked=True)
            .execution_options(populate_existing=True)
        )
    ).first()
    if row is None:
        return "skipped"
    lead, business = row
    if lead.delivery != READY or business.deleted_at is not None:
        await db.commit()  # release the lock
        return "skipped"
    if not await credit_svc.has_usable_contact(db, business.id):
        lead.delivery = NO_CONTACT  # its contacts were suppressed or invalidated since it was researched
        await db.commit()
        return "skipped"
    if per and not lead.pre_existing and not lead.credits_charged:
        try:
            await credit_svc.charge(db, campaign.workspace_id, per, campaign_id=campaign.id, business_id=business.id)
        except credit_svc.InsufficientCredits:  # charge() changed nothing
            await db.commit()  # release the lock; the lead stays READY for a later run
            return "no_credits"
        lead.credits_charged = per
    lead.delivery = DELIVERED
    if lead.qualified:
        # The customer's CRM hears of it once per lead (dedupe key), in the same commit as the delivery.
        await webhook_svc.lead_qualified(db, business)
    await db.commit()  # releases the lead and workspace row locks straight away
    return "delivered"


async def deliver_lead(db: AsyncSession, campaign: Campaign, lead_id: uuid.UUID) -> tuple[int, bool]:
    """Deliver (and charge) one READY lead now. Returns (delivered, out_of_credits)."""
    workspace = await db.get(Workspace, campaign.workspace_id)
    per = await credits_per_lead(db, campaign, workspace)
    outcome = await _deliver_one(db, campaign, per, lead_id)
    return int(outcome == "delivered"), outcome == "no_credits"


async def deliver(db: AsyncSession, campaign: Campaign, limit: int) -> tuple[int, bool]:
    """Deliver up to `limit` READY leads, best final score first, charging each one once.

    Returns (delivered, out_of_credits). A lead the balance cannot pay for stays READY for a later run.
    """
    if limit <= 0:
        return 0, False
    workspace = await db.get(Workspace, campaign.workspace_id)
    per = await credits_per_lead(db, campaign, workspace)
    ids = (
        await db.scalars(
            select(CampaignLead.id)
            .join(Business, Business.id == CampaignLead.business_id)
            .where(
                CampaignLead.campaign_id == campaign.id,
                CampaignLead.delivery == READY,
                Business.deleted_at.is_(None),
            )
            .order_by(
                CampaignLead.score.is_(None),
                CampaignLead.score.desc(),
                CampaignLead.promise.desc(),
                CampaignLead.created_at,
            )
        )
    ).all()
    delivered = 0
    for lead_id in ids:
        if delivered >= limit:
            break
        outcome = await _deliver_one(db, campaign, per, lead_id)
        if outcome == "no_credits":
            return delivered, True
        delivered += outcome == "delivered"
    return delivered, False


# ---------------------------------------------------------------- what a client may see

# Stats that describe the screening behind the delivered leads (how many were searched, names seen on the way).
INTERNAL_STATS = ("discovered", "duplicates_removed", "recent_found", "internal")
# Activity log entries that count or name businesses beyond what the client receives.
INTERNAL_EVENTS = frozenset(
    {
        "provider_done",
        "dedup_done",
        "dedup_done_excluded",
        "relevance_filtered",
        "location_filtered",
        "scoring_done",
        "decision_makers_done",
        "decision_makers_rejected",
        "social_search_done",
        "research_failed",
        "analysis_failed",
    }
)
# Live activity lines that name the business being worked on.
NAMED_ACTIVITY = frozenset({"researching", "social_profiles", "analyzing", "scored"})


def client_stats(stats: dict | None) -> dict:
    return {k: v for k, v in (stats or {}).items() if k not in INTERNAL_STATS}


def client_event(data: dict | None) -> bool:
    """Whether a job event may be shown to the client (platform admins see every event)."""
    return (data or {}).get("t") not in INTERNAL_EVENTS


def client_message(payload: dict) -> dict | None:
    """A live (SSE) message as a client receives it; None when it is not for them."""
    kind = payload.get("type")
    if kind == "event":
        return payload if client_event(payload.get("data")) else None
    if kind == "progress":
        out = {**payload, "stats": client_stats(payload.get("stats")), "cost": None}
        if (payload.get("activity_t") or {}).get("t") in NAMED_ACTIVITY:
            out["activity"], out["activity_t"] = None, None
        return out
    return payload
