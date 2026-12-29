"""The outreach sending queue: one email at a time, in order, in the client's hours, within the daily limit."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.models import Campaign, OutreachActivity, OutreachDraft, Workspace
from app.models.enums import Role
from app.services import drafts as svc
from app.services import mailer, send_window
from app.services import outreach_mail as mail
from tests.conftest import login, make_user
from tests.test_outreach import MAILBOX, _activities, _connect, _lead, _verified, sent  # noqa: F401 - fixture

EMAIL = {"subject": "Hi", "body": "Hello"}


def _open_day() -> datetime:
    """A Tuesday 08:00 UTC some weeks ahead: office hours in every country used here, and past every cancel window."""
    day = datetime.now(UTC).replace(hour=8, minute=0, second=0, microsecond=0) + timedelta(days=21)
    return day + timedelta(days=(1 - day.weekday()) % 7)


TUESDAY = _open_day()


@pytest.fixture(autouse=True)
async def _no_other_queued_emails(db):
    """Emails approved by earlier tests (other workspaces) must not be sent or counted during this one."""
    await db.execute(update(OutreachDraft).where(OutreachDraft.status == svc.APPROVED).values(status=svc.SKIPPED))
    await db.commit()


@pytest.fixture
async def mailbox(client, sent):  # noqa: F811
    await _verified(client, sent)
    return sent


async def _submit(client, lead, contacts, **kw):
    return await client.post(f"/api/v1/leads/{lead.id}/outreach/email",
                             json={**EMAIL, "contact_id": str(contacts["email"].id), **kw})


async def _queue(client, db, ws_id, n: int, **kw) -> list:
    """`n` leads, each with an approved email, in approval order."""
    leads = []
    for i in range(n):
        b, c = await _lead(db, ws_id, email=f"q{i}-{kw.get('country', 'SA')}@lead.example", **{"country": "SA", **kw})
        r = await _submit(client, b, c)
        assert r.status_code == 201 and r.json()["status"] == "queued", r.text
        leads.append(b)
    return leads


def _to(sent) -> list[str]:  # noqa: F811
    return [msg["To"] for msg, _ in sent]


async def _sent_earlier(db, lead, at: datetime, n: int = 1) -> None:
    db.add_all(OutreachActivity(business_id=lead.id, type="sent_email", payload={}, created_at=at) for _ in range(n))
    await db.commit()


async def _set_ws(db, ws_id, **values) -> None:
    await db.execute(update(Workspace).where(Workspace.id == ws_id).values(**values))
    await db.commit()


# ---------------------------------------------------------------- pace and order


async def test_emails_leave_one_at_a_time_oldest_approval_first(client, db, owner, mailbox):
    await _queue(client, db, owner[1].id, 3)
    assert mailbox == []  # approving sends nothing by itself
    assert (await svc.send_due(db, now=TUESDAY))["sent"] == 1
    assert (await svc.send_due(db, now=TUESDAY + timedelta(minutes=5, seconds=50)))["resting"] == 1
    assert _to(mailbox) == ["q0-SA@lead.example"]
    assert (await svc.send_due(db, now=TUESDAY + timedelta(minutes=12)))["sent"] == 1
    assert (await svc.send_due(db, now=TUESDAY + timedelta(minutes=24)))["sent"] == 1
    assert _to(mailbox) == ["q0-SA@lead.example", "q1-SA@lead.example", "q2-SA@lead.example"]


async def test_the_pause_is_saved_before_the_mailbox_is_contacted(client, db, owner, mailbox, monkeypatch):
    """A worker that dies during a send leaves the pause behind, so the next email still waits."""
    await _queue(client, db, owner[1].id, 2)

    class Died(BaseException):
        pass

    def die(msg, cfg=None):
        raise Died

    monkeypatch.setattr(mailer, "_send_sync", die)
    with pytest.raises(Died):
        await svc.send_due(db, now=TUESDAY)
    await db.rollback()
    monkeypatch.setattr(mailer, "_send_sync", lambda msg, cfg=None: mailbox.append((msg, cfg)))
    assert (await svc.send_due(db, now=TUESDAY + timedelta(minutes=1)))["resting"] == 1
    assert (await svc.send_due(db, now=TUESDAY + timedelta(minutes=12)))["sent"] == 1
    assert _to(mailbox) == ["q1-SA@lead.example"]  # the interrupted one is never sent again by itself


async def test_an_email_that_cannot_go_does_not_use_up_a_pause(client, db, owner, mailbox):
    first, _ = await _queue(client, db, owner[1].id, 2)
    first.crm_status = "do_not_contact"
    await db.commit()
    assert (await svc.send_due(db, now=TUESDAY))["skipped"] == 1
    assert (await svc.send_due(db, now=TUESDAY + timedelta(minutes=1)))["sent"] == 1
    assert _to(mailbox) == ["q1-SA@lead.example"]


async def test_workspaces_do_not_wait_for_each_other(app, client, db, owner, mailbox):
    await _queue(client, db, owner[1].id, 1)
    user, ws = await make_user(db)
    other = await login(app, user.email)
    await _connect(other)
    await other.post("/api/v1/outreach/mailbox/test")
    await _queue(other, db, ws.id, 1)
    await other.aclose()
    assert (await svc.send_due(db, now=TUESDAY))["sent"] == 2


async def test_a_suspended_workspace_sends_nothing_until_it_is_restored(client, db, owner, mailbox):
    await _queue(client, db, owner[1].id, 1)
    await _set_ws(db, owner[1].id, suspended_at=datetime.now(UTC))
    assert (await svc.send_due(db, now=TUESDAY))["waiting"] == 1 and mailbox == []
    await _set_ws(db, owner[1].id, suspended_at=None)
    assert (await svc.send_due(db, now=TUESDAY))["sent"] == 1


# ---------------------------------------------------------------- the client's hours


async def test_a_closed_country_lets_the_others_pass(client, db, owner, mailbox):
    friday = TUESDAY + timedelta(days=3)
    await _queue(client, db, owner[1].id, 1, country="SA")
    await _queue(client, db, owner[1].id, 1, country="AE")
    assert (await svc.send_due(db, now=friday))["sent"] == 1
    assert _to(mailbox) == ["q0-AE@lead.example"]
    assert (await svc.send_due(db, now=friday + timedelta(hours=1)))["closed"] == 1
    assert (await svc.send_due(db, now=friday + timedelta(days=2)))["sent"] == 1  # Sunday in Riyadh


async def test_a_lead_without_a_country_follows_its_campaign(client, db, owner, mailbox):
    c = Campaign(workspace_id=owner[1].id, name="Dubai", country="AE", industry="dental", status="completed")
    db.add(c)
    await db.flush()
    b, contacts = await _lead(db, owner[1].id, country=None)
    db.add(OutreachDraft(business_id=b.id, campaign_id=c.id, contact_id=contacts["email"].id, language="en",
                         tone="professional", length="short", provider="template", status="pending_review",
                         email_subject="Hi", email_body="Hello"))
    await db.commit()
    d = await db.scalar(select(OutreachDraft).where(OutreachDraft.business_id == b.id))
    assert (await client.post(f"/api/v1/outreach/drafts/{d.id}/approve")).json()["status"] == "approved"
    assert (await svc.send_due(db, now=TUESDAY + timedelta(days=5)))["closed"] == 1  # Sunday: open in UTC+3, not Dubai
    assert (await svc.send_due(db, now=TUESDAY + timedelta(days=3)))["sent"] == 1  # Friday


async def test_only_an_admin_chooses_the_hours_and_they_apply_to_waiting_emails(app, client, db, owner, mailbox):
    await _queue(client, db, owner[1].id, 1)
    night = TUESDAY.replace(hour=23)
    assert (await client.get("/api/v1/outreach/mailbox")).json()["hours"] == "business"
    assert (await svc.send_due(db, now=night))["closed"] == 1
    analyst, _ = await make_user(db, role=Role.ANALYST, workspace=owner[1])
    a = await login(app, analyst.email)
    assert (await a.put("/api/v1/outreach/hours", json={"hours": "any"})).status_code == 403
    await a.aclose()
    assert (await client.put("/api/v1/outreach/hours", json={"hours": "never"})).status_code == 422
    assert (await client.put("/api/v1/outreach/hours", json={"hours": "any"})).json()["hours"] == "any"
    assert (await svc.send_due(db, now=night))["sent"] == 1


# ---------------------------------------------------------------- the daily limit


async def test_a_new_sender_has_the_full_daily_limit_and_continues_tomorrow(
    client, db, owner, mailbox, monkeypatch
):
    [lead] = await _queue(client, db, owner[1].id, 1)
    limit = (await client.get("/api/v1/outreach/mailbox")).json()["daily_limit"]
    assert limit == 50
    await _sent_earlier(db, lead, TUESDAY.replace(hour=5), n=limit - 1)
    assert (await svc.send_due(db, now=TUESDAY))["sent"] == 1
    await _queue(client, db, owner[1].id, 1, country="AE")
    # The email just sent is recorded at the real time, not at TUESDAY: this one stands in for it.
    await _sent_earlier(db, lead, TUESDAY)
    assert (await svc.send_due(db, now=TUESDAY + timedelta(hours=1)))["daily_limit"] == 1

    async def by_the_real_clock(db, workspace_id):
        """`send_email` counts from the real today, where these records of a future day would all be today's."""

    monkeypatch.setattr(mail, "check_limits", by_the_real_clock)
    assert (await svc.send_due(db, now=TUESDAY + timedelta(days=1)))["sent"] == 1


# ---------------------------------------------------------------- what enters the queue


async def test_a_lead_who_replied_gets_the_email_at_once(client, db, owner, mailbox):
    await _set_ws(db, owner[1].id, outreach_next_at=datetime.now(UTC) + timedelta(hours=1))
    for i, status in enumerate(("replied", "meeting_scheduled")):
        b, c = await _lead(db, owner[1].id, status=status, email=f"r{i}@lead.example")
        assert (await _submit(client, b, c)).json() == {"status": "sent", "expected_at": None}
    assert _to(mailbox) == ["r0@lead.example", "r1@lead.example"]


async def test_one_queued_email_per_lead_even_when_approved_twice_at_once(client, db, owner, mailbox):
    b, c = await _lead(db, owner[1].id)
    results = await asyncio.gather(*(_submit(client, b, c) for _ in range(3)))
    assert sorted(r.status_code for r in results) == [201, 409, 409]
    assert {r.json()["error"]["code"] for r in results if r.status_code == 409} == {"already_queued"}


async def test_an_untested_mailbox_queues_nothing(client, db, owner, sent):  # noqa: F811
    await _connect(client)
    b, c = await _lead(db, owner[1].id)
    r = await _submit(client, b, c)
    assert r.status_code == 409 and r.json()["error"]["code"] == "mailbox_not_verified"
    assert not (await db.scalars(select(OutreachDraft).where(OutreachDraft.business_id == b.id))).all()


async def test_a_domain_without_a_mail_server_is_refused(client, db, owner, mailbox, no_mail_domains):
    no_mail_domains.add("website-only.example")
    b, c = await _lead(db, owner[1].id, email="info@website-only.example")
    r = await _submit(client, b, c)
    assert r.status_code == 409 and r.json()["error"]["code"] == "no_mail_server"


async def test_a_domain_that_lost_its_mail_server_while_waiting_ends_failed(
    client, db, owner, mailbox, no_mail_domains
):
    [b] = await _queue(client, db, owner[1].id, 1)
    no_mail_domains.add("lead.example")
    assert (await svc.send_due(db, now=TUESDAY))["skipped"] == 1
    items = (await client.get("/api/v1/outreach/drafts", params={"status": "failed"})).json()["items"]
    assert [i["error"] for i in items] == ["no_mail_server"] and mailbox == []


async def test_bulk_approval_queues_the_good_ones_and_explains_the_rest(client, db, owner, mailbox, no_mail_domains):
    no_mail_domains.add("bad.example")
    ids = []
    for email in ("a@good.example", "b@bad.example", "c@good.example"):
        b, c = await _lead(db, owner[1].id, email=email, country="SA")
        d = OutreachDraft(business_id=b.id, contact_id=c["email"].id, language="en", tone="professional",
                          length="short", provider="template", status="pending_review", email_subject="Hi",
                          email_body="Hello")
        db.add(d)
        await db.commit()
        ids.append(str(d.id))
    r = await client.post("/api/v1/outreach/drafts/bulk", json={"ids": ids, "action": "approve"})
    assert r.json() == {"changed": 2} and mailbox == []
    counts = (await client.get("/api/v1/outreach/drafts/counts")).json()
    assert counts["approved"] == 2 and counts["failed"] == 1 and counts["pending_review"] == 0


async def test_writing_again_to_a_lead_keeps_the_first_email_in_the_record(client, db, owner, mailbox):
    b, c = await _lead(db, owner[1].id, country="SA")
    await _submit(client, b, c, subject="First")
    await svc.send_due(db, now=TUESDAY)
    first = await db.scalar(select(OutreachDraft).where(OutreachDraft.business_id == b.id))
    r = await _submit(client, b, c, subject="Second", draft_id=str(first.id), follow_up_days=7)
    assert r.json()["status"] == "queued"
    await svc.send_due(db, now=TUESDAY + timedelta(hours=1))
    rows = (await db.scalars(select(OutreachDraft).where(OutreachDraft.business_id == b.id)
                             .execution_options(populate_existing=True))).all()
    assert {(d.email_subject, d.status) for d in rows} == {("First", "sent"), ("Second", "sent")}
    await db.refresh(b)
    assert (b.follow_up_at - b.last_contacted_at).days == 7  # the choice made when it was queued
    assert len(await _activities(db, b, "sent_email")) == 2


# ---------------------------------------------------------------- the times shown


async def test_forecast_follows_order_pause_hours_and_daily_limit(client, db, owner, mailbox, monkeypatch):
    ws = owner[1].id
    leads = await _queue(client, db, ws, 12)

    async def ten(db):
        return 10

    monkeypatch.setattr(mail, "daily_limit", ten)
    await _set_ws(db, ws, outreach_next_at=TUESDAY + timedelta(minutes=4))
    by_lead = {d.business_id: d.id for d in await db.scalars(
        select(OutreachDraft).where(OutreachDraft.business_id.in_([b.id for b in leads])))}
    times = await svc.forecast(db, ws, TUESDAY)
    got = [times[by_lead[b.id]] for b in leads]
    assert got[:2] == [TUESDAY + timedelta(minutes=4), TUESDAY + timedelta(minutes=13)]
    assert got[9].date() == TUESDAY.date()
    tomorrow = (TUESDAY + timedelta(days=1)).replace(hour=6)  # the day's ten are used up: 09:00 in Riyadh
    assert got[10:] == [tomorrow, tomorrow + send_window.average_gap("business")]


async def test_the_list_shows_the_order_and_the_expected_time(client, db, owner, mailbox):
    leads = await _queue(client, db, owner[1].id, 3)
    items = (await client.get("/api/v1/outreach/drafts", params={"status": "approved"})).json()["items"]
    assert [i["business_id"] for i in items] == [str(b.id) for b in leads]
    times = [i["expected_at"] for i in items]
    assert all(times) and times == sorted(times) and len(set(times)) == 3
    r = await client.post(f"/api/v1/outreach/drafts/{items[0]['id']}/cancel")
    assert r.json()["status"] == "pending_review" and r.json()["expected_at"] is None
    await client.put("/api/v1/outreach/mailbox", json={**MAILBOX, "from_name": "New"})  # untested again: no promise
    items = (await client.get("/api/v1/outreach/drafts", params={"status": "approved"})).json()["items"]
    assert [i["expected_at"] for i in items] == [None, None]
