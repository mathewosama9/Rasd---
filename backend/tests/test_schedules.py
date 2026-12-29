"""Recurring campaigns: cycles, no stacking, pausing on credits, charging only new clients, and the API rules.

Nothing waits on real time: schedules are made due by moving `next_run_at` into the past, Celery dispatches are
captured (`dispatched`), and the one cycle that runs end to end is executed inline with the offline import source.
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.models import AuditLog, Campaign, CampaignSchedule, CampaignSource, Notification, Workspace
from app.models.enums import CreditKind, ProviderStatus, Role
from app.services import credits as credit_svc
from app.services import schedules as svc
from app.services.providers import ProviderState
from tests.conftest import login, make_user, run_latest
from tests.test_credits import balance, campaign_body, charges, fund, rows, start


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "scraping_enabled", False)
    monkeypatch.setattr(s, "email_mx_check", False)


def _connected(monkeypatch, keys=("osm",)):
    async def state(db, workspace_id, key):
        return ProviderState(ProviderStatus.CONNECTED if key in keys else ProviderStatus.REQUIRES_API_KEY)

    monkeypatch.setattr("app.services.providers.provider_state", state)


@pytest.fixture
async def defaults(db, monkeypatch):
    """The admin's research settings for the test (one shared row, restored afterwards); osm counts as connected."""
    _connected(monkeypatch)
    s = await credit_svc.platform_settings(db)
    before = dict(s.research_defaults or {})
    s.research_defaults = {"sources": ["osm"], "concurrency": 2, "ai_analysis": False, "min_score": 0,
                           "exclude_duplicates": False}
    await db.commit()
    yield s
    s.research_defaults = before
    await db.commit()


@pytest.fixture(autouse=True)
async def _no_other_due_schedules(db):
    """Schedules left due by earlier tests (other workspaces) must not run during this one."""
    from sqlalchemy import update

    await db.execute(update(CampaignSchedule).values(active=False))
    await db.commit()


async def _template(db, owner, *, sources=("osm",), status="completed", **kw) -> Campaign:
    user, ws = owner
    c = Campaign(workspace_id=ws.id, created_by=user.id, name=kw.pop("name", "Dentists Riyadh"), status=status,
                 country="SA", city="Riyadh", industry="dental_clinics",
                 settings={"target_count": 15, "concurrency": 9, "exclude_duplicates": False},
                 stats={}, **kw)
    c.sources = [CampaignSource(provider_key=k, manual_urls=[]) for k in sources]
    db.add(c)
    await db.commit()
    return c


async def _due(db, template: Campaign, frequency="weekly", **kw) -> CampaignSchedule:
    now = datetime.now(UTC)
    s = CampaignSchedule(workspace_id=template.workspace_id, template_campaign_id=template.id,
                         created_by=template.created_by, frequency=frequency, anchor_day=now.day,
                         next_run_at=now - timedelta(minutes=1), active=True, **kw)
    db.add(s)
    await db.commit()
    return s


async def _cycles(db, s: CampaignSchedule) -> list[Campaign]:
    return list(await db.scalars(
        select(Campaign).where(Campaign.schedule_id == s.id).order_by(Campaign.created_at)
        .execution_options(populate_existing=True)
    ))


async def _fresh(s: CampaignSchedule) -> CampaignSchedule:
    async with get_sessionmaker()() as session:
        return await session.get(CampaignSchedule, s.id)


async def _count(db, model, *where) -> int:
    return int(await db.scalar(select(func.count()).select_from(model).where(*where)))


# ---------------------------------------------------------------- dates


def test_weekly_is_seven_days_and_monthly_keeps_its_day_through_short_months():
    jan31 = datetime(2027, 1, 31, 9, tzinfo=UTC)
    assert svc.next_after(jan31, "weekly", 31) == datetime(2027, 2, 7, 9, tzinfo=UTC)
    feb = svc.next_after(jan31, "monthly", 31)
    assert feb == datetime(2027, 2, 28, 9, tzinfo=UTC)
    assert svc.next_after(feb, "monthly", 31) == datetime(2027, 3, 31, 9, tzinfo=UTC)  # back to the 31st
    assert svc.next_after(datetime(2028, 1, 31, tzinfo=UTC), "monthly", 31) == datetime(2028, 2, 29, tzinfo=UTC)
    assert svc.next_after(datetime(2027, 12, 15, tzinfo=UTC), "monthly", 15) == datetime(2028, 1, 15, tzinfo=UTC)
    # A cycle that ran late does not start a burst of catch-up cycles.
    late = svc.following(datetime(2027, 1, 1, tzinfo=UTC), "weekly", 1, now=datetime(2027, 1, 30, tzinfo=UTC))
    assert late == datetime(2027, 2, 5, tzinfo=UTC)


# ---------------------------------------------------------------- the beat task


async def test_a_cycle_copies_the_template_with_todays_admin_settings_and_no_duplicates(
    db, owner, defaults, dispatched
):
    template = await _template(db, owner)
    s = await _due(db, template)
    before = s.next_run_at
    assert (await svc.run_due(db))["started"] == 1
    [copy] = await _cycles(db, s)
    assert copy.status == "queued" and len(dispatched) == 1 and copy.name.startswith("Dentists Riyadh · ")
    assert copy.settings["exclude_duplicates"] is True  # always, though the admin default is off
    assert copy.settings["concurrency"] == 2 and copy.settings["target_count"] == 15  # admin's, and the client's count
    assert [x.provider_key for x in copy.sources] == ["osm"]
    s = await _fresh(s)
    assert s.last_campaign_id == copy.id and s.last_status == "started"
    assert s.next_run_at == before + timedelta(days=7)
    assert await _count(db, AuditLog, AuditLog.action == "schedule.cycle_started",
                        AuditLog.entity_id == str(s.id)) == 1

    # The admin changes the settings; the next cycle runs on the new ones.
    defaults.research_defaults = {**defaults.research_defaults, "concurrency": 3}
    await db.commit()
    copy.status = "completed"
    row = await db.get(CampaignSchedule, s.id)
    row.next_run_at = datetime.now(UTC) - timedelta(seconds=5)
    await db.commit()
    assert (await svc.run_due(db))["started"] == 1
    second = (await _cycles(db, s))[-1]
    assert second.id != copy.id and second.settings["concurrency"] == 3


async def test_two_ticks_at_once_start_one_cycle(db, owner, defaults, dispatched):
    s = await _due(db, await _template(db, owner))
    async with get_sessionmaker()() as s1, get_sessionmaker()() as s2:
        a, b = await asyncio.gather(svc.run_due(s1), svc.run_due(s2))
    assert a["started"] + b["started"] == 1
    assert len(await _cycles(db, s)) == 1 and len(dispatched) == 1


async def test_no_new_cycle_while_the_last_one_is_still_running(db, owner, defaults, dispatched):
    s = await _due(db, await _template(db, owner))
    await svc.run_due(db)
    for _ in range(2):  # due again, but the copy is still queued
        row = await db.get(CampaignSchedule, s.id, populate_existing=True)
        row.next_run_at = datetime.now(UTC) - timedelta(seconds=5)
        await db.commit()
        assert (await svc.run_due(db))["postponed"] == 1
    assert len(await _cycles(db, s)) == 1
    assert (await _fresh(s)).last_status == "postponed"
    assert await _count(db, AuditLog, AuditLog.action == "schedule.postponed", AuditLog.entity_id == str(s.id)) == 1


@pytest.fixture
async def metered(db):
    return await make_user(db, billing_exempt=False)


async def _notes(db, ws_id, kind) -> int:
    return await _count(db, Notification, Notification.workspace_id == ws_id, Notification.kind == kind)


async def test_no_credits_pauses_the_schedule_and_tells_the_customer_once(db, metered, defaults, dispatched):
    s = await _due(db, await _template(db, metered))
    assert (await svc.run_due(db))["paused"] == 1
    assert (await svc.run_due(db)) == {"started": 0, "postponed": 0, "paused": 0, "stopped": 0, "failed": 0}
    s = await _fresh(s)
    assert s.active is False and s.paused_reason == "credits" and s.paused_at is not None
    assert await _cycles(db, s) == [] and dispatched == []
    assert await _notes(db, metered[1].id, "schedule_paused") == 1


async def test_an_ended_trial_pauses_with_its_own_reason(db, metered, defaults, dispatched):
    await fund(db, metered[1], 50, CreditKind.TRIAL_GRANT)
    ws = await db.get(Workspace, metered[1].id)
    ws.trial_ends_at = datetime.now(UTC) - timedelta(days=1)
    await db.commit()
    s = await _due(db, await _template(db, metered))
    await svc.run_due(db)
    s = await _fresh(s)
    assert s.paused_reason == "trial" and await _cycles(db, s) == []
    assert await _notes(db, metered[1].id, "schedule_paused") == 1


async def test_a_suspended_workspace_or_a_pending_account_does_not_start(db, owner, defaults, dispatched):
    user, ws = owner
    s = await _due(db, await _template(db, owner))
    ws.suspended_at = datetime.now(UTC)
    await db.commit()
    await svc.run_due(db)
    assert (await _fresh(s)).paused_reason == "suspended"
    ws.suspended_at = None
    user.approval_status = "pending"
    row = await db.get(CampaignSchedule, s.id, populate_existing=True)
    row.active = True
    await db.commit()
    await svc.run_due(db)
    assert (await _fresh(s)).paused_reason == "pending"
    assert await _cycles(db, s) == [] and dispatched == []
    assert await _notes(db, ws.id, "schedule_paused") == 0  # these have their own messages
    user.approval_status = "approved"
    await db.commit()


async def test_no_search_source_pauses_and_keeps_the_schedule(db, owner, defaults, dispatched, monkeypatch):
    _connected(monkeypatch, keys=())
    s = await _due(db, await _template(db, owner))
    assert (await svc.run_due(db))["paused"] == 1
    s = await _fresh(s)
    assert s is not None and s.paused_reason == "no_sources" and dispatched == []


async def test_a_deleted_template_stops_its_schedule(db, owner, defaults, dispatched):
    template = await _template(db, owner)
    s = await _due(db, template)
    template.deleted_at = datetime.now(UTC)
    await db.commit()
    assert (await svc.run_due(db))["stopped"] == 1
    assert (await _fresh(s)).active is False and dispatched == []


async def test_cycles_charge_only_new_clients(app, db, metered, defaults, dispatched, monkeypatch):
    """Two cycles in a row on the same list: the second finds only clients the workspace has, and costs nothing."""
    _connected(monkeypatch, keys=("osm", "import"))
    user, ws = metered
    await fund(db, ws, 10)
    client = await login(app, user.email)
    entries = rows("cycle", with_phone=3)
    first = await start(client, campaign_body("Cycle", entries))
    await client.aclose()
    assert await run_latest(first["id"]) == "completed" and await balance(db, ws) == 7
    template = await db.get(Campaign, uuid.UUID(first["id"]))
    # The API refuses to repeat an uploaded list; the cycle mechanics are the same, so it is set up directly here.
    s = await _due(db, template)
    assert (await svc.run_due(db))["started"] == 1
    [copy] = await _cycles(db, s)
    assert await run_latest(str(copy.id)) == "completed"
    assert await balance(db, ws) == 7 and await charges(db, str(copy.id)) == []
    assert await svc.new_clients(db, copy.id) == 0 and await svc.credits_used(db, copy.id) == 0
    notes = list(await db.scalars(select(Notification).where(Notification.user_id == user.id)))
    [cycle_note] = [n for n in notes if n.kind == "schedule_cycle_done"]
    assert cycle_note.params["new"] == 0 and cycle_note.params["credits"] == 0
    assert [n.kind for n in notes].count("campaign_completed") == 1  # the first, ordinary search only


# ---------------------------------------------------------------- the API


async def test_set_read_change_and_remove_a_schedule(client, db, owner, dispatched):
    c = await _template(db, owner)
    r = await client.put(f"/api/v1/campaigns/{c.id}/schedule", json={"frequency": "weekly"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["active"] is True and data["frequency"] == "weekly" and data["campaign_name"] == c.name
    next_run = datetime.fromisoformat(data["next_run_at"])
    assert timedelta(days=6, hours=23) < next_run - datetime.now(UTC) <= timedelta(days=7)
    assert (await client.get(f"/api/v1/campaigns/{c.id}/schedule")).json()["id"] == data["id"]
    r = await client.put(f"/api/v1/campaigns/{c.id}/schedule", json={"frequency": "monthly", "active": False})
    assert r.json()["frequency"] == "monthly" and r.json()["active"] is False and r.json()["paused_reason"] == "manual"
    listed = (await client.get("/api/v1/schedules")).json()
    assert [x["id"] for x in listed] == [data["id"]]
    assert (await client.delete(f"/api/v1/campaigns/{c.id}/schedule")).status_code == 200
    assert (await client.get(f"/api/v1/campaigns/{c.id}/schedule")).json() is None
    actions = set(await db.scalars(select(AuditLog.action).where(AuditLog.entity_id == data["id"])))
    assert {"schedule.created", "schedule.updated", "schedule.deleted"} <= actions


async def test_demo_searches_and_own_lists_cannot_repeat(client, db, owner):
    for kw in ({"is_demo": True, "sources": ("demo",)}, {"sources": ("import",)}, {"sources": ("manual",)}):
        c = await _template(db, owner, **kw)
        r = await client.put(f"/api/v1/campaigns/{c.id}/schedule", json={"frequency": "weekly"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "not_schedulable", kw


async def test_viewers_cannot_schedule(app, db, owner):
    c = await _template(db, owner)
    viewer, _ = await make_user(db, role=Role.VIEWER, workspace=owner[1])
    v = await login(app, viewer.email)
    assert (await v.put(f"/api/v1/campaigns/{c.id}/schedule", json={"frequency": "weekly"})).status_code == 403
    assert (await v.get(f"/api/v1/campaigns/{c.id}/schedule")).status_code == 200  # reading is fine
    await v.aclose()
    analyst, _ = await make_user(db, role=Role.ANALYST, workspace=owner[1])
    a = await login(app, analyst.email)
    assert (await a.put(f"/api/v1/campaigns/{c.id}/schedule", json={"frequency": "weekly"})).status_code == 200
    await a.aclose()


async def test_another_workspace_cannot_see_or_touch_a_schedule(app, client, db, owner):
    c = await _template(db, owner)
    sid = (await client.put(f"/api/v1/campaigns/{c.id}/schedule", json={"frequency": "weekly"})).json()["id"]
    other, _ = await make_user(db)
    o = await login(app, other.email)
    assert (await o.get("/api/v1/schedules")).json() == []
    assert (await o.get(f"/api/v1/campaigns/{c.id}/schedule")).status_code == 404
    assert (await o.put(f"/api/v1/campaigns/{c.id}/schedule", json={"frequency": "weekly"})).status_code == 404
    assert (await o.delete(f"/api/v1/campaigns/{c.id}/schedule")).status_code == 404
    assert (await o.post(f"/api/v1/schedules/{sid}/resume")).status_code == 404
    await o.aclose()


async def test_resume_checks_credits_first_and_never_happens_by_itself(app, db, metered, defaults, dispatched):
    user, ws = metered
    c = await _template(db, metered)
    s = await _due(db, c)
    await svc.run_due(db)  # no credits: paused
    client = await login(app, user.email)
    r = await client.post(f"/api/v1/schedules/{s.id}/resume")
    assert r.status_code == 402 and r.json()["error"]["code"] == "insufficient_credits"
    await fund(db, ws, 20)
    await svc.run_due(db)
    assert (await _fresh(s)).active is False  # topping up alone does not restart it
    r = await client.post(f"/api/v1/schedules/{s.id}/resume")
    assert r.status_code == 200 and r.json()["active"] is True and r.json()["paused_reason"] is None
    assert datetime.fromisoformat(r.json()["next_run_at"]) <= datetime.now(UTC) + timedelta(seconds=5)
    assert (await svc.run_due(db))["started"] == 1  # the overdue cycle starts on the next tick
    await client.aclose()


async def test_turning_a_schedule_on_without_credits_is_refused(app, db, metered):
    user, _ = metered
    c = await _template(db, metered)
    client = await login(app, user.email)
    r = await client.put(f"/api/v1/campaigns/{c.id}/schedule", json={"frequency": "weekly"})
    assert r.status_code == 402
    await client.aclose()


async def test_deleting_the_campaign_removes_its_schedule(client, db, owner):
    c = await _template(db, owner)
    assert (await client.put(f"/api/v1/campaigns/{c.id}/schedule", json={"frequency": "weekly"})).status_code == 200
    assert (await client.delete(f"/api/v1/campaigns/{c.id}")).status_code == 200
    assert await db.scalar(select(CampaignSchedule).where(CampaignSchedule.template_campaign_id == c.id)) is None


async def test_admin_summary_is_for_platform_admins(app, db, platform_admin, defaults, dispatched):
    c = await _template(db, platform_admin)
    await _due(db, c)
    admin = await login(app, platform_admin[0].email)
    data = (await admin.get("/api/v1/admin/schedules/summary")).json()
    assert data["active"] >= 1 and data["due_today"] >= 1 and isinstance(data["paused"], dict)
    await admin.aclose()
    customer, _ = await make_user(db)
    other = await login(app, customer.email)
    assert (await other.get("/api/v1/admin/schedules/summary")).status_code == 403
    await other.aclose()


async def test_the_telegram_card_offers_weekly_repeat_only_where_it_can_repeat(db, owner):
    from app.services.notifications import _keyboard, completion_text

    def has_repeat(c):
        return any(b.get("callback_data", "").startswith("c:rep:") for row in _keyboard(c, True)["inline_keyboard"]
                   for b in row)

    plain = await _template(db, owner)
    assert has_repeat(plain)
    for c in (await _template(db, owner, sources=("import",)), await _template(db, owner, is_demo=True),
              await _template(db, owner, status="failed")):
        assert not has_repeat(c)
    cycle = await _template(db, owner, schedule_id=uuid.uuid4())
    assert not has_repeat(cycle)
    text = completion_text(cycle, "ar", credits_used=4, new_clients=4)
    assert "العملاء الجدد في هذه الدورة: 4" in text and "بحث متكرر" in text


async def test_one_broken_schedule_does_not_stop_the_others(db, owner, defaults, dispatched, monkeypatch):
    first, second = await _template(db, owner, name="Broken"), await _template(db, owner, name="Fine")
    broken = await _due(db, first)
    fine = await _due(db, second)
    broken_template, broken_id, fine_id = first.id, broken.id, fine.id
    real = svc.campaign_svc.duplicate_campaign

    async def duplicate(db_, template, *a, **kw):
        if template.id == broken_template:
            raise RuntimeError("boom")
        return await real(db_, template, *a, **kw)

    monkeypatch.setattr(svc.campaign_svc, "duplicate_campaign", duplicate)
    result = await svc.run_due(db)
    assert (result["started"], result["failed"]) == (1, 1)
    assert await _count(db, Campaign, Campaign.schedule_id == fine_id) == 1
    assert await _count(db, Campaign, Campaign.schedule_id == broken_id) == 0
