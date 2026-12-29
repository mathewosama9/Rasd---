"""Outreach automation: the tested mailbox, drafts written for delivered leads (review / auto), the review queue,
automatic sending with a cancel window, pausing on a refused login, writing style and templates."""

import smtplib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.models import Business, Campaign, CampaignLead, Notification, OutreachDraft
from app.services import drafts as drafts_svc
from app.services import mailer
from app.services import outreach_mail as mail
from app.services import pitch as pitch_svc
from tests.test_outreach import MAILBOX, _activities, _connect, _fresh, _lead, _verified, sent  # noqa: F401 - fixture


class _NoAI:
    available = False


@pytest.fixture(autouse=True)
def _no_ai(monkeypatch):
    """Drafts come from the stored-facts template: deterministic and offline."""

    async def no_ai(db, workspace_id):
        return _NoAI()

    monkeypatch.setattr(pitch_svc, "_ai", no_ai)


@pytest.fixture(autouse=True)
async def _any_time(db, owner):
    """These tests run at any hour; office hours are tested in test_outreach_queue.py."""
    owner[1].outreach_hours = "any"
    await db.commit()


@pytest.fixture(autouse=True)
async def _no_leftovers(db):
    """The writer and the sender serve every workspace: what earlier tests left must not be counted in this one."""
    await db.execute(update(CampaignLead).where(CampaignLead.outreach_state.is_(None)).values(outreach_state="old"))
    await db.execute(update(OutreachDraft).where(OutreachDraft.status == "approved").values(status="skipped"))
    await db.commit()


async def _campaign(db, ws_id, mode: str, **kw) -> Campaign:
    c = Campaign(workspace_id=ws_id, name="Dentists", country="SA", industry="dental", status="completed",
                 outreach={"mode": mode}, **kw)
    db.add(c)
    await db.commit()
    return c


async def _delivered(db, campaign: Campaign, business) -> CampaignLead:
    lead = CampaignLead(campaign_id=campaign.id, business_id=business.id, discovered_via="import",
                        delivery="delivered", qualified=True, score=80.0)
    db.add(lead)
    await db.commit()
    return lead


async def _drafts(db, business) -> list[OutreachDraft]:
    bid = business if isinstance(business, uuid.UUID) else business.id
    q = select(OutreachDraft).where(OutreachDraft.business_id == bid)
    return list((await db.scalars(q.execution_options(populate_existing=True))).all())


# ---------------------------------------------------------------- the mailbox


async def test_test_message_verifies_the_mailbox_and_new_settings_reset_it(client, db, owner, sent):  # noqa: F811
    await _connect(client)
    box = (await client.get("/api/v1/outreach/mailbox")).json()
    assert box["connected"] and not box["verified"] and box["paused"] is None
    assert box["sent_today"] == 0 and box["daily_limit"] > 0
    await client.post("/api/v1/outreach/mailbox/test")
    assert (await client.get("/api/v1/outreach/mailbox")).json()["verified"] is True
    await client.put("/api/v1/outreach/mailbox", json={**MAILBOX, "from_name": "Shop 2"})
    assert (await client.get("/api/v1/outreach/mailbox")).json()["verified"] is False


async def test_auto_mode_needs_a_tested_mailbox(client, db, owner, sent):  # noqa: F811
    c = await _campaign(db, owner[1].id, "off")
    r = await client.put(f"/api/v1/campaigns/{c.id}/outreach", json={"mode": "auto"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "mailbox_not_verified"
    assert (await client.put(f"/api/v1/campaigns/{c.id}/outreach", json={"mode": "review"})).status_code == 200
    await _verified(client, sent)
    r = await client.put(f"/api/v1/campaigns/{c.id}/outreach", json={"mode": "auto"})
    assert r.status_code == 200 and r.json()["outreach"]["mode"] == "auto"


# ---------------------------------------------------------------- writing drafts for delivered leads


async def test_review_mode_writes_one_draft_per_delivered_lead(client, db, owner):
    c = await _campaign(db, owner[1].id, "review")
    b, contacts = await _lead(db, owner[1].id)
    nobody, _ = await _lead(db, owner[1].id, email=None, normalized_domain="x.example")
    await _delivered(db, c, b)
    await _delivered(db, c, nobody)
    off = await _campaign(db, owner[1].id, "off")
    other, _ = await _lead(db, owner[1].id, normalized_domain="y.example")
    await _delivered(db, off, other)

    result = await drafts_svc.write_due(db)
    assert result == {"queued": 1, "no_email": 1}
    [d] = await _drafts(db, b)
    assert d.status == "pending_review" and d.campaign_id == c.id and d.contact_id == contacts["email"].id
    assert d.email_body and d.original_body == d.email_body
    assert await _drafts(db, other) == []
    assert await drafts_svc.write_due(db) == {}  # each lead is seen once

    items = (await client.get("/api/v1/outreach/drafts", params={"campaign_id": str(c.id)})).json()["items"]
    assert [i["business_name"] for i in items] == ["Lead Co"]
    assert items[0]["recipients"][0]["value"] == "owner@lead.example"
    # The campaign is finished and every draft is written: its creator hears once.
    notes = (await db.scalars(select(Notification).where(Notification.kind == "outreach_review_ready"))).all()
    assert len(notes) == 1


async def test_a_lead_already_contacted_or_suppressed_gets_no_draft(client, db, owner):
    c = await _campaign(db, owner[1].id, "review")
    b, _ = await _lead(db, owner[1].id, last_contacted_at=datetime.now(UTC))
    s, _ = await _lead(db, owner[1].id, status="do_not_contact", normalized_domain="s.example")
    await _delivered(db, c, b)
    await _delivered(db, c, s)
    assert await drafts_svc.write_due(db) == {"exists": 1, "suppressed": 1}


# ---------------------------------------------------------------- the review queue


async def test_edit_then_approve_queues_sends_and_learns_the_style(client, db, owner, sent):  # noqa: F811
    await _verified(client, sent)
    c = await _campaign(db, owner[1].id, "review")
    b, _ = await _lead(db, owner[1].id)
    await _delivered(db, c, b)
    await drafts_svc.write_due(db)
    [d] = await _drafts(db, b)
    mine = "مرحبًا،\n\nنحن نعمل مع العيادات في الرياض لتنظيم المواعيد. هل يناسبكم اتصال قصير هذا الأسبوع؟\n\nأحمد"
    r = await client.patch(f"/api/v1/outreach/drafts/{d.id}", json={"email_subject": "موعد قصير", "email_body": mine})
    assert r.status_code == 200 and r.json()["edited"] is True
    r = await client.post(f"/api/v1/outreach/drafts/{d.id}/approve")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved" and r.json()["expected_at"] and sent == []
    assert (await drafts_svc.send_due(db))["sent"] == 1
    [(msg, _)] = sent
    assert msg["Subject"] == "موعد قصير" and "تنظيم المواعيد" in msg.get_content()
    assert (await _fresh(db, b)).crm_status == "contacted"
    style = (await client.get("/api/v1/outreach/style")).json()
    assert style["examples"][0]["body"] == mine and style["configured"] is True
    # A sent email cannot be edited or sent twice.
    assert (await client.post(f"/api/v1/outreach/drafts/{d.id}/approve")).status_code == 409


async def test_bulk_approve_needs_a_tested_mailbox_and_skip_works(client, db, owner, sent):  # noqa: F811
    c = await _campaign(db, owner[1].id, "review")
    b, _ = await _lead(db, owner[1].id)
    await _delivered(db, c, b)
    await drafts_svc.write_due(db)
    [d] = await _drafts(db, b)
    r = await client.post("/api/v1/outreach/drafts/bulk", json={"ids": [str(d.id)], "action": "approve"})
    assert r.status_code == 409
    r = await client.post("/api/v1/outreach/drafts/bulk", json={"ids": [str(d.id)], "action": "skip"})
    assert r.json() == {"changed": 1}
    assert (await _drafts(db, b))[0].status == "skipped"
    assert (await client.post(f"/api/v1/outreach/drafts/{d.id}/restore")).json()["status"] == "pending_review"


# ---------------------------------------------------------------- automatic sending


async def test_auto_mode_sends_after_the_cancel_window(client, db, owner, sent):  # noqa: F811
    await _verified(client, sent)
    c = await _campaign(db, owner[1].id, "auto")
    b, _ = await _lead(db, owner[1].id)
    await _delivered(db, c, b)
    await drafts_svc.write_due(db)
    [d] = await _drafts(db, b)
    assert d.status == "approved" and d.send_after > datetime.now(UTC)

    assert (await drafts_svc.send_due(db))["sent"] == 0  # still inside the window
    later = datetime.now(UTC) + drafts_svc.CANCEL_WINDOW + timedelta(seconds=5)
    assert (await drafts_svc.send_due(db, now=later))["sent"] == 1
    assert len(sent) == 1
    [d] = await _drafts(db, b)
    assert d.status == "sent" and d.sent_at is not None
    assert len(await _activities(db, b, "sent_email")) == 1


async def test_cancel_returns_an_approved_email_to_review(client, db, owner, sent):  # noqa: F811
    await _verified(client, sent)
    c = await _campaign(db, owner[1].id, "auto")
    b, _ = await _lead(db, owner[1].id)
    await _delivered(db, c, b)
    await drafts_svc.write_due(db)
    [d] = await _drafts(db, b)
    assert (await client.post(f"/api/v1/outreach/drafts/{d.id}/cancel")).json()["status"] == "pending_review"
    later = datetime.now(UTC) + timedelta(hours=1)
    assert (await drafts_svc.send_due(db, now=later))["sent"] == 0 and sent == []


async def test_a_refused_login_pauses_automatic_sending_and_keeps_the_draft(
    client, db, owner, sent, monkeypatch  # noqa: F811
):
    await _verified(client, sent)
    c = await _campaign(db, owner[1].id, "auto")
    b, _ = await _lead(db, owner[1].id)
    await _delivered(db, c, b)
    await drafts_svc.write_due(db)

    def refuse(msg, cfg=None):
        raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

    monkeypatch.setattr(mailer, "_send_sync", refuse)
    later = datetime.now(UTC) + timedelta(hours=1)
    assert (await drafts_svc.send_due(db, now=later))["paused"] == 1
    [d] = await _drafts(db, b)
    assert d.status == "approved"  # kept for when the mailbox is fixed
    box = (await client.get("/api/v1/outreach/mailbox")).json()
    assert box["paused"] == "auth" and box["verified"] is False
    assert (await drafts_svc.send_due(db, now=later))["waiting"] == 1  # no retry against a refusing mailbox
    notes = (await db.scalars(select(Notification).where(Notification.kind == "outreach_paused"))).all()
    assert notes
    # The mailbox works again: the same email goes out, once.
    monkeypatch.setattr(mailer, "_send_sync", lambda msg, cfg=None: sent.append((msg, cfg)))
    await client.post("/api/v1/outreach/mailbox/test")
    sent.clear()
    assert (await drafts_svc.send_due(db, now=later))["sent"] == 1 and len(sent) == 1


async def _approved(client, db, owner, sent):  # noqa: F811
    """One lead with an approved email whose cancel window has passed at the returned time."""
    await _verified(client, sent)
    c = await _campaign(db, owner[1].id, "auto")
    b, _ = await _lead(db, owner[1].id)
    await _delivered(db, c, b)
    await drafts_svc.write_due(db)
    return b, datetime.now(UTC) + timedelta(hours=1)


async def test_an_error_after_the_mailbox_took_the_message_never_sends_it_twice(
    client, db, owner, sent, monkeypatch  # noqa: F811
):
    b, later = await _approved(client, db, owner, sent)
    bid = b.id

    async def broken(*args, **kwargs):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(pitch_svc, "learn_from_edit", broken)  # runs after the SMTP server accepted the message
    assert (await drafts_svc.send_due(db, now=later))["failed"] == 1
    assert (await drafts_svc.send_due(db, now=later))["failed"] == 0
    assert len(sent) == 1
    [d] = await _drafts(db, bid)
    assert d.status == "failed" and d.error == "unconfirmed"
    assert len(await _activities(db, await db.get(Business, bid), "email_failed")) == 1  # counts in the daily limit


async def test_an_email_interrupted_while_sending_is_reported_not_resent(client, db, owner, sent):  # noqa: F811
    b, later = await _approved(client, db, owner, sent)
    [d] = await _drafts(db, b)

    async def claimed(minutes: int) -> None:
        at = datetime.now(UTC) - timedelta(minutes=minutes)
        await db.execute(
            update(OutreachDraft).where(OutreachDraft.id == d.id).values(status="sending", updated_at=at)
        )
        await db.commit()

    await claimed(1)  # another worker may still be on it
    await drafts_svc.send_due(db, now=later)
    assert (await _drafts(db, b))[0].status == "sending"
    # The customer sees it among the scheduled ones and can no longer change it.
    assert (await client.get("/api/v1/outreach/drafts/counts")).json()["approved"] == 1
    items = (await client.get("/api/v1/outreach/drafts", params={"status": "approved"})).json()["items"]
    assert [i["status"] for i in items] == ["sending"]
    for path in ("approve", "skip", "cancel"):
        assert (await client.post(f"/api/v1/outreach/drafts/{d.id}/{path}")).status_code == 409
    assert (await client.delete(f"/api/v1/outreach/drafts/{d.id}")).status_code == 409

    await claimed(30)  # the worker died
    await drafts_svc.send_due(db, now=later)
    [d] = await _drafts(db, b)
    assert d.status == "failed" and d.error == "unconfirmed" and sent == []


async def test_the_daily_limit_keeps_the_email_waiting(client, db, owner, sent, monkeypatch):  # noqa: F811
    await _verified(client, sent)

    async def none_left(db):
        return 0

    monkeypatch.setattr(mail, "daily_limit", none_left)
    c = await _campaign(db, owner[1].id, "auto")
    b, _ = await _lead(db, owner[1].id)
    await _delivered(db, c, b)
    await drafts_svc.write_due(db)
    bid = b.id
    now = datetime.now(UTC) + timedelta(hours=1)
    assert (await drafts_svc.send_due(db, now=now))["daily_limit"] == 1
    [d] = await _drafts(db, bid)
    assert d.status == "approved" and sent == []


# ---------------------------------------------------------------- style and templates


def test_template_variables_without_a_value_leave_no_trace():
    values = {"company_name": "عيادة النور", "decision_maker_name": "", "city": "الرياض"}
    assert pitch_svc.render("مرحبًا {{decision_maker_name}}،", values) == "مرحبًا،"
    assert pitch_svc.render("Hello {{ decision_maker_name }}, {{company_name}} in {{city}}.", values) == (
        "Hello, عيادة النور in الرياض."
    )
    assert pitch_svc.render("{{unknown}} hi", values) == "hi"


async def test_a_fixed_template_is_filled_in_and_signed(client, db, owner):
    r = await client.post("/api/v1/outreach/templates", json={
        "name": "قصير", "mode": "fixed", "subject": "فكرة لـ {{company_name}}",
        "body": "مرحبًا {{decision_maker_name}}،\nنساعد الشركات في {{city}}.",
    })
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    r = await client.put("/api/v1/outreach/style", json={"signature": "أحمد — متجري", "default_template_id": tid})
    assert r.status_code == 200 and r.json()["configured"]
    b, _ = await _lead(db, owner[1].id, city="جدة")
    r = await client.post(f"/api/v1/leads/{b.id}/pitch", json={})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["email_subject"] == "فكرة لـ Lead Co"
    assert d["email_body"] == "مرحبًا،\nنساعد الشركات في جدة.\n\nأحمد — متجري"
    assert d["contact_id"] is not None


async def test_schedule_copies_keep_the_outreach_mode(db, owner):
    from sqlalchemy.orm import selectinload

    from app.services.campaigns import duplicate_campaign

    c = await _campaign(db, owner[1].id, "review", settings={"target_count": 10})
    c.outreach = {"mode": "review", "template_id": None, "notified": True}
    await db.commit()
    c = await db.scalar(
        select(Campaign).where(Campaign.id == c.id).options(selectinload(Campaign.sources))
        .execution_options(populate_existing=True)
    )
    copy = await duplicate_campaign(db, c, owner[0].id)
    assert copy.outreach == {"mode": "review", "template_id": None}
    await db.rollback()


async def test_drafts_of_another_workspace_are_not_reachable(client, db, owner):
    from tests.conftest import make_user

    _, other_ws = await make_user(db)
    c = await _campaign(db, other_ws.id, "review")
    b, _ = await _lead(db, other_ws.id)
    await _delivered(db, c, b)
    await drafts_svc.write_due(db)
    [d] = await _drafts(db, b)
    assert (await client.patch(f"/api/v1/outreach/drafts/{d.id}", json={"email_body": "x"})).status_code == 404
    assert (await client.get("/api/v1/outreach/drafts")).json()["total"] == 0
