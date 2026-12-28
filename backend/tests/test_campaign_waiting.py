"""What a customer sees while a campaign runs: live counters, usable leads, time left, the early notice."""

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update

from app.models import Campaign, CampaignLead, CampaignRun, Notification, NotificationDelivery
from app.models.enums import CampaignStatus
from app.research.pipeline import FIRST_READY_LEADS, CampaignPipeline
from app.services.notify.catalog import KINDS
from app.services.notify.events import campaign_first_ready
from tests.conftest import run_latest
from tests.test_api import create


def bare_pipeline(**attrs) -> CampaignPipeline:
    """A pipeline without a run, for the pure decisions that need no database."""
    p = CampaignPipeline.__new__(CampaignPipeline)
    p._rate_start = None
    p._typical_lead_seconds = None
    p.__dict__.update(attrs)
    return p


def stats(total, done, leads=10):
    return {
        "progress": {"total_units": total, "completed_units": done},
        "unique_leads": leads,
        "target": 20,
    }


async def test_found_counter_moves_during_discovery_not_only_after_it(client, dispatched, monkeypatch, db):
    seen = []
    original = CampaignPipeline.push_progress

    async def spy(self, *args, **kwargs):
        if self.campaign.stage == "discovery":
            seen.append((self.checkpoint.get("discovered", 0), len(self.checkpoint.get("recent_found", []))))
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(CampaignPipeline, "push_progress", spy)
    camp = await create(client)
    assert await run_latest(camp["id"]) == "completed"
    assert seen[-1][0] > 0  # a push made inside the discovery stage already carries the count
    assert 0 < seen[-1][1] <= 12  # and a short list of names, never the whole result set
    campaign = await db.get(Campaign, uuid.UUID(camp["id"]))
    await db.refresh(campaign)
    assert campaign.stats["discovered"] == seen[-1][0]  # counted once, not again when the stage closes
    # Platform admins see it; the client is never shown how many were screened, nor their names.
    client_view = (await client.get(f"/api/v1/campaigns/{camp['id']}")).json()["stats"]
    assert "discovered" not in client_view and "recent_found" not in client_view


async def test_leads_are_delivered_before_the_final_scoring_stage(client, dispatched, monkeypatch):
    seen = {}
    original = CampaignPipeline.stage_scoring

    async def spy(self):
        seen.update(await self.compute_stats())
        return await original(self)

    monkeypatch.setattr(CampaignPipeline, "stage_scoring", spy)
    camp = await create(client)
    assert await run_latest(camp["id"]) == "completed"
    # Each lead is scored and delivered as soon as it is researched; the client's counters cover those only.
    assert seen["ready"] == seen["unique_leads"] == seen["scored"] > 0


async def test_ready_sort_puts_usable_leads_first_and_flags_them(client, dispatched, db):
    camp = await create(client)
    await run_latest(camp["id"])
    rows = (await db.scalars(select(CampaignLead).where(CampaignLead.campaign_id == camp["id"]))).all()
    usable = next(r for r in rows if r.delivery == "delivered")  # screened-only rows are never listed
    for lead in rows:
        lead.enriched = lead.scored = lead is usable
    await db.commit()
    body = (await client.get("/api/v1/leads", params={"campaign_id": camp["id"], "sort": "ready"})).json()
    flags = [next(c for c in row["campaigns"] if c["id"] == camp["id"])["ready"] for row in body["items"]]
    assert body["items"][0]["id"] == str(usable.business_id)
    assert flags == [True] + [False] * (len(flags) - 1)


def test_best_leads_are_researched_first():
    def row(name, promise=0.0, **biz):
        return SimpleNamespace(promise=promise), SimpleNamespace(name=name, **biz)

    rows = [
        row("neither", website_url=None, contact_count=0),
        row("contact", website_url=None, contact_count=2),
        row("site", website_url="https://a.example", contact_count=0),
        row("both", website_url="https://b.example", contact_count=1),
        row("rated", promise=6.5, website_url=None, contact_count=0),  # best listing (rating, sources) first
    ]
    ranked = sorted(rows, key=CampaignPipeline._research_rank)
    assert [b.name for _, b in ranked] == ["rated", "both", "site", "contact", "neither"]


def test_eta_unknown_until_there_is_a_pace():
    assert bare_pipeline()._eta_seconds(stats(None, 0)) is None
    assert bare_pipeline()._eta_seconds(stats(30, 0)) is None
    assert bare_pipeline()._eta_seconds(stats(0, 0, leads=0)) is None


def test_eta_starts_from_recent_runs_then_uses_this_runs_pace(monkeypatch):
    p = bare_pipeline(_typical_lead_seconds=30.0)
    assert p._eta_seconds(stats(None, 0, leads=0)) == 600  # 20 targeted leads at 30s, before dedup
    clock = [1000.0]
    monkeypatch.setattr("app.research.pipeline.time.monotonic", lambda: clock[0])
    assert p._eta_seconds(stats(30, 0)) == 300  # measured pace not available yet
    clock[0] = 1040.0
    assert p._eta_seconds(stats(30, 10)) == 80  # 4s per unit, 20 units left


async def test_typical_pace_needs_enough_real_runs(client, dispatched, db):
    camp = await create(client)
    await run_latest(camp["id"])
    real = await db.get(Campaign, camp["id"])
    p = bare_pipeline(db=db, campaign=real)

    await p._load_typical_pace()  # demo campaign: its speed says nothing about real searches
    assert p._typical_lead_seconds is None

    # The database is shared: real campaigns left by other tests would count as "recent real runs".
    await db.execute(update(Campaign).where(Campaign.id != real.id).values(is_demo=True))
    real.is_demo = False
    run = await db.scalar(select(CampaignRun).where(CampaignRun.campaign_id == real.id))
    now = datetime.now(UTC)
    for n, seconds in enumerate((100, 300), start=2):
        db.add(
            CampaignRun(
                campaign_id=real.id,
                run_number=n,
                status=CampaignStatus.COMPLETED,
                started_at=now - timedelta(seconds=seconds),
                finished_at=now,
                counters={"unique_leads": 10},
            )
        )
    run.status = CampaignStatus.COMPLETED
    run.started_at, run.finished_at, run.counters = now - timedelta(seconds=200), now, {"unique_leads": 10}
    await db.commit()
    await p._load_typical_pace()
    assert p._typical_lead_seconds == pytest.approx(20.0)


async def test_first_ready_notice_fires_once_and_only_when_useful(monkeypatch):
    sent = []

    async def fake_notice(_db, _campaign, ready):
        sent.append(ready)

    monkeypatch.setattr("app.research.pipeline.campaign_first_ready", fake_notice)

    class Db:
        async def commit(self):
            pass

    numbers = {"ready": FIRST_READY_LEADS - 1, "target": 20}

    async def fake_stats():
        return numbers

    p = bare_pipeline(
        db=Db(),
        campaign=SimpleNamespace(is_demo=False),
        only_business=None,
        run=SimpleNamespace(checkpoint={}),
        partial_reasons=[],
        compute_stats=fake_stats,
    )
    await p._note_first_ready()
    assert sent == []  # too few yet
    numbers.update(ready=FIRST_READY_LEADS, target=FIRST_READY_LEADS + 1)
    await p._note_first_ready()
    assert sent == []  # nearly finished: the completion notice is about to arrive anyway
    numbers.update(ready=FIRST_READY_LEADS, target=20)
    await p._note_first_ready()
    await p._note_first_ready()
    assert sent == [FIRST_READY_LEADS]  # once per campaign


async def test_first_ready_notice_never_emails(client, dispatched, db):
    assert "email" not in KINDS["campaign_first_ready"].channels
    camp = await create(client)
    await run_latest(camp["id"])
    campaign = await db.get(Campaign, camp["id"])
    await campaign_first_ready(db, campaign, 5)
    await db.commit()
    note = await db.scalar(select(Notification).where(Notification.kind == "campaign_first_ready"))
    assert note is not None
    channels = set(
        (
            await db.scalars(
                select(NotificationDelivery.channel).where(NotificationDelivery.notification_id == note.id)
            )
        ).all()
    )
    assert "email" not in channels
