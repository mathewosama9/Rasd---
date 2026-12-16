"""Delivery: the client gets exactly the count they asked for, is charged for exactly that, sees nothing of the
businesses screened beyond it, and can ask for more ("get more").

Delivery is progressive: a researched lead that passes the quality bar is delivered (and charged) at once; the rest
wait in reserve and fill a shortfall at the end, best score first.

Campaigns use the import provider with phone numbers only (no websites), so nothing touches the network.
"""

import asyncio
import json
import uuid

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models import Business, Campaign, CampaignLead, CampaignRun
from app.research.pipeline import CampaignPipeline
from tests.conftest import login, make_user, run_latest
from tests.test_credits import balance, campaign_body, charges, fund, rows, start


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "scraping_enabled", False)
    monkeypatch.setattr(s, "email_mx_check", False)


@pytest.fixture
async def account(app, db):
    """A metered (non-exempt) workspace and its logged-in owner; fund it with `fund`."""
    user, ws = await make_user(db, billing_exempt=False)
    client = await login(app, user.email)
    yield client, ws
    await client.aclose()


async def leads_of(db, campaign_id: str) -> list[CampaignLead]:
    q = select(CampaignLead).where(CampaignLead.campaign_id == uuid.UUID(campaign_id))
    return list((await db.scalars(q.execution_options(populate_existing=True))).all())


def named(tag: str, good: int, weak: int = 0, without: int = 0) -> list[str]:
    """Import rows with a phone each: "Good" ones pass the quality bar (see `bar`), "Weak" ones do not."""
    base = abs(hash(tag)) % 1000
    out = [{"name": f"{tag} Weak {i}", "phone": f"+96611{base:03d}1{i:03d}"} for i in range(weak)]
    out += [{"name": f"{tag} Good {i}", "phone": f"+96611{base:03d}2{i:03d}"} for i in range(good)]
    out += [{"name": f"{tag} Shop {i}"} for i in range(without)]
    return [json.dumps({**r, "line": n + 2}) for n, r in enumerate(out)]


@pytest.fixture
def bar(monkeypatch):
    """Deterministic scores: "Weak i" scores 20 + i (below the bar of 50), everything else 80."""
    original = CampaignPipeline._score_one

    async def score(self, lead, business):
        await original(self, lead, business)
        words = business.name.split()
        lead.score = 20.0 + int(words[-1]) if "Weak" in words else 80.0
        lead.qualified = lead.score >= 50
        await self.db.commit()

    monkeypatch.setattr(CampaignPipeline, "_score_one", score)


def states(leads: list[CampaignLead]) -> dict[str, int]:
    out: dict[str, int] = {}
    for lead in leads:
        out[lead.delivery] = out.get(lead.delivery, 0) + 1
    return out


async def delivered_names(db, campaign_id: str) -> set[str]:
    q = (
        select(Business.name)
        .join(CampaignLead, CampaignLead.business_id == Business.id)
        .where(CampaignLead.campaign_id == uuid.UUID(campaign_id), CampaignLead.delivery == "delivered")
    )
    return set((await db.scalars(q.execution_options(populate_existing=True))).all())


async def test_exactly_the_requested_count_is_delivered_and_charged(account, db, dispatched, bar):
    client, ws = account
    await fund(db, ws, 50)
    camp = await start(client, campaign_body("Exact", named("exact", good=12, without=2), target_count=5, min_score=50))
    assert await run_latest(camp["id"]) == "completed"

    # Each lead passes the bar, so research stops as soon as 5 are delivered; the rest is never researched.
    got = states(await leads_of(db, camp["id"]))
    assert got["delivered"] == 5 and got.get("ready", 0) == 0 and got.get("no_contact", 0) == 0
    assert got["pending"] == 14 - 5
    assert await balance(db, ws) == 45 and len(await charges(db, camp["id"])) == 5

    # The client sees 5, everywhere.
    c = (await client.get(f"/api/v1/campaigns/{camp['id']}")).json()
    assert c["stats"]["unique_leads"] == 5 and c["stats"]["target"] == 5 and c["stats"]["ready"] == 5
    assert c["stats"]["progress"]["percent"] == 100
    assert not {"internal", "discovered", "duplicates_removed", "recent_found"} & set(c["stats"])
    page = (await client.get(f"/api/v1/leads?campaign_id={camp['id']}&page_size=100")).json()
    assert page["total"] == 5
    everything = (await client.get("/api/v1/leads?page_size=200")).json()
    assert everything["total"] == 5
    runs = (await client.get(f"/api/v1/campaigns/{camp['id']}/runs")).json()
    assert all("internal" not in r["counters"] for r in runs)
    events = (await client.get(f"/api/v1/campaigns/{camp['id']}/events/history")).json()
    assert not {"provider_done", "dedup_done", "scoring_done"} & {(e["data"] or {}).get("t") for e in events}

    # A screened business that was not delivered cannot be opened by id either.
    hidden = next(x for x in await leads_of(db, camp["id"]) if x.delivery != "delivered")
    assert (await client.get(f"/api/v1/leads/{hidden.business_id}")).status_code == 404


async def test_quality_bar_delivers_progressively_and_tops_up_from_the_best_reserve(
    account, db, dispatched, bar, monkeypatch
):
    client, ws = account
    await fund(db, ws, 50)
    camp = await start(client, campaign_body("Bar", named("bar", good=3, weak=6), target_count=5, min_score=50))

    seen: list[tuple[int, int, int]] = []  # (delivered in the db, leads the client lists, counter the client sees)
    hidden_opened: list[int] = []
    finish = CampaignPipeline._finish_lead

    async def watch(self, lead, business):
        await finish(self, lead, business)
        leads = await leads_of(db, camp["id"])
        delivered = states(leads).get("delivered", 0)
        listed = (await client.get(f"/api/v1/leads?campaign_id={camp['id']}&page_size=100")).json()["total"]
        counter = (await client.get(f"/api/v1/campaigns/{camp['id']}")).json()["stats"].get("ready", 0)
        seen.append((delivered, listed, counter))
        for x in leads:
            if x.delivery == "ready":  # in reserve: researched and reachable, but not the client's
                hidden_opened.append((await client.get(f"/api/v1/leads/{x.business_id}")).status_code)

    monkeypatch.setattr(CampaignPipeline, "_finish_lead", watch)
    assert await run_latest(camp["id"]) == "completed"

    # While it ran the client saw exactly what had been delivered, never more; the reserve stayed closed.
    assert seen and all(d == listed == counter for d, listed, counter in seen)
    assert max(d for d, _, _ in seen) == 3  # the three above the bar, delivered as they were found
    assert hidden_opened and set(hidden_opened) == {404}

    # Only three passed the bar; the end of the run filled the gap with the two best of the reserve.
    best = {"bar Good 0", "bar Good 1", "bar Good 2", "bar Weak 5", "bar Weak 4"}
    assert await delivered_names(db, camp["id"]) == best
    assert states(await leads_of(db, camp["id"])) == {"delivered": 5, "ready": 4}
    assert await balance(db, ws) == 45 and len(await charges(db, camp["id"])) == 5


async def test_get_more_is_instant_from_the_reserve(account, db, dispatched, bar):
    client, ws = account
    await fund(db, ws, 50)
    camp = await start(client, campaign_body("More", named("more", good=2, weak=4), target_count=3, min_score=50))
    await run_latest(camp["id"])
    assert states(await leads_of(db, camp["id"])) == {"delivered": 3, "ready": 3}
    runs_before = len(dispatched)

    r = await client.post(f"/api/v1/campaigns/{camp['id']}/more", json={"count": 2})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "completed" and r.json()["stats"]["target"] == 5
    assert len(dispatched) == runs_before  # nothing to search: the reserve already held them
    assert states(await leads_of(db, camp["id"])) == {"delivered": 5, "ready": 1}
    assert {"more Weak 2", "more Weak 1"} <= await delivered_names(db, camp["id"])  # the best of the reserve
    assert await balance(db, ws) == 45
    assert (await client.get(f"/api/v1/leads?campaign_id={camp['id']}")).json()["total"] == 5


async def test_get_more_runs_again_for_the_rest(account, db, dispatched, bar):
    client, ws = account
    await fund(db, ws, 50)
    camp = await start(client, campaign_body("Again", named("again", good=12), target_count=5))
    await run_latest(camp["id"])
    assert states(await leads_of(db, camp["id"])) == {"delivered": 5, "pending": 7}

    r = await client.post(f"/api/v1/campaigns/{camp['id']}/more", json={"count": 4})
    assert r.status_code == 200 and r.json()["status"] == "queued"
    assert await run_latest(camp["id"]) == "completed"
    assert states(await leads_of(db, camp["id"])) == {"delivered": 9, "pending": 3}
    assert await balance(db, ws) == 41

    # Asking for more than is left: what exists is delivered, and the client is told it was all there was.
    r = await client.post(f"/api/v1/campaigns/{camp['id']}/more", json={"count": 10})
    assert r.status_code == 200
    assert await run_latest(camp["id"]) == "completed"
    assert states(await leads_of(db, camp["id"])) == {"delivered": 12}
    assert await balance(db, ws) == 38
    events = (await client.get(f"/api/v1/campaigns/{camp['id']}/events/history")).json()
    assert any((e["data"] or {}).get("t") == "fewer_found" for e in events)


async def test_get_more_after_a_shortfall_charges_exactly_the_count(account, db, dispatched, bar):
    client, ws = account
    await fund(db, ws, 3)
    camp = await start(client, campaign_body("Short", named("short", good=10), target_count=5))
    # The balance pays for 3 of the 5: those 3 stay delivered and the run stops.
    assert await run_latest(camp["id"]) == "partially_completed"
    assert states(await leads_of(db, camp["id"]))["delivered"] == 3
    assert (await client.get(f"/api/v1/leads?campaign_id={camp['id']}")).json()["total"] == 3

    await fund(db, ws, 10)
    r = await client.post(f"/api/v1/campaigns/{camp['id']}/more", json={"count": 2})
    assert r.status_code == 200, r.text
    assert r.json()["stats"]["target"] == 5  # 3 delivered + 2 more, not the old 5 + 2
    assert await run_latest(camp["id"]) == "completed"
    assert states(await leads_of(db, camp["id"]))["delivered"] == 5
    assert await balance(db, ws) == 8 and len(await charges(db, camp["id"])) == 5


async def test_concurrent_get_more_starts_one_run_and_charges_once(account, db, dispatched, bar):
    client, ws = account
    await fund(db, ws, 50)
    camp = await start(client, campaign_body("Twice", named("twice", good=10), target_count=3))
    await run_latest(camp["id"])
    runs_before = len(dispatched)

    url = f"/api/v1/campaigns/{camp['id']}/more"
    first, second = await asyncio.gather(client.post(url, json={"count": 2}), client.post(url, json={"count": 2}))
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    assert len(dispatched) == runs_before + 1
    assert await run_latest(camp["id"]) == "completed"
    assert states(await leads_of(db, camp["id"]))["delivered"] == 5
    assert await balance(db, ws) == 45


async def test_cancel_keeps_what_was_delivered(account, db, dispatched, bar, monkeypatch):
    client, ws = account
    await fund(db, ws, 50)
    camp = await start(client, campaign_body("Stop", named("stop", good=10), target_count=8))
    finish = CampaignPipeline._finish_lead

    async def cancel_after_two(self, lead, business):
        await finish(self, lead, business)
        if states(await leads_of(db, camp["id"])).get("delivered") == 2:
            assert (await client.post(f"/api/v1/campaigns/{camp['id']}/cancel")).status_code == 200

    monkeypatch.setattr(CampaignPipeline, "_finish_lead", cancel_after_two)
    assert await run_latest(camp["id"]) == "cancelled"
    assert states(await leads_of(db, camp["id"]))["delivered"] == 2
    assert await balance(db, ws) == 48 and len(await charges(db, camp["id"])) == 2
    assert (await client.get(f"/api/v1/leads?campaign_id={camp['id']}")).json()["total"] == 2


async def test_rejecting_a_shared_business_does_not_delete_it(account, db, dispatched, bar):
    client, ws = account
    await fund(db, ws, 50)
    entries = named("shared", good=4)
    first = await start(client, campaign_body("First", entries, target_count=2))
    await run_latest(first["id"])
    second = await start(client, campaign_body("Second", [*entries, *named("own", good=1)], target_count=1))
    await run_latest(second["id"])

    campaign = await db.get(Campaign, uuid.UUID(second["id"]))
    run = await db.scalar(select(CampaignRun).where(CampaignRun.campaign_id == campaign.id))
    pipeline = CampaignPipeline(db, campaign, run)
    rows = (
        await db.execute(
            select(CampaignLead, Business)
            .join(Business, Business.id == CampaignLead.business_id)
            .where(CampaignLead.campaign_id == campaign.id, CampaignLead.delivery != "delivered")
        )
    ).all()
    shared = next((lead, b) for lead, b in rows if b.name.startswith("shared"))
    own = next((lead, b) for lead, b in rows if b.name.startswith("own"))
    for lead, business in (shared, own):
        await pipeline._drop_lead(lead, business)
    await db.commit()
    assert shared[1].deleted_at is None  # the first campaign still holds it
    assert own[1].deleted_at is not None  # only this campaign brought it in


async def test_first_leads_ready_notice_is_sent(account, db, dispatched, bar, monkeypatch):
    client, ws = account
    await fund(db, ws, 50)
    sent: list[int] = []

    async def notice(db_, campaign, ready):
        sent.append(ready)

    monkeypatch.setattr("app.research.pipeline.campaign_first_ready", notice)
    camp = await start(client, campaign_body("Early", named("early", good=12), target_count=10))
    assert await run_latest(camp["id"]) == "completed"
    assert sent == [5]


async def test_get_more_guards(account, db, dispatched):
    client, ws = account
    await fund(db, ws, 6)
    camp = await start(client, campaign_body("Guard", rows("guard", with_phone=8), target_count=5))
    r = await client.post(f"/api/v1/campaigns/{camp['id']}/more", json={"count": 2})
    assert r.status_code == 409  # still queued: not finished
    await run_latest(camp["id"])
    assert await balance(db, ws) == 1
    r = await client.post(f"/api/v1/campaigns/{camp['id']}/more", json={"count": 2})
    assert r.status_code == 402 and r.json()["error"]["code"] == "insufficient_credits"
    assert (await client.post(f"/api/v1/campaigns/{camp['id']}/more", json={"count": 0})).status_code == 422


async def test_unreachable_businesses_are_neither_counted_nor_charged(account, db, dispatched):
    client, ws = account
    await fund(db, ws, 50)
    camp = await start(client, campaign_body("Reach", rows("reach", with_phone=2, without=6), target_count=5))
    assert await run_latest(camp["id"]) == "completed"
    got = states(await leads_of(db, camp["id"]))
    assert got["delivered"] == 2 and got["no_contact"] == 6
    assert await balance(db, ws) == 48
    assert (await client.get(f"/api/v1/leads?campaign_id={camp['id']}")).json()["total"] == 2


async def test_undelivered_businesses_cannot_be_reached_by_bulk_actions_or_inbound_webhooks(
    account, db, dispatched, bar, app
):
    import httpx

    from tests.test_webhooks import _endpoint, _signed

    client, ws = account
    await fund(db, ws, 50)
    camp = await start(client, campaign_body("Shut", named("shut", good=1, weak=3), target_count=1, min_score=50))
    await run_latest(camp["id"])
    hidden = next(x for x in await leads_of(db, camp["id"]) if x.delivery == "ready")

    r = await client.post("/api/v1/leads/bulk", json={"ids": [str(hidden.business_id)], "action": "set_status",
                                                     "value": "won"})
    assert r.status_code == 200
    e, secret = await _endpoint(db, ws.id)
    raw, headers = _signed(secret, {"lead_id": str(hidden.business_id), "crm_status": "won"})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as anon:
        r = await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)
    assert r.status_code == 404 and r.json()["error"]["code"] == "lead_not_found"
    business = await db.get(Business, hidden.business_id, populate_existing=True)
    assert business.crm_status == "new"
