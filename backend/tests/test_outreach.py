"""Outreach: WhatsApp/reply/call logging, one-at-a-time email from the customer's own mailbox, follow-ups."""

import smtplib
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import pytest
from sqlalchemy import select

from app.models import Business, BusinessContact, Notification, OutreachActivity, ProviderConfiguration
from app.models.enums import Role, SuppressionKind
from app.services import credits as credit_svc
from app.services import mailer
from app.services import outreach_mail as mail
from app.services import providers as provider_svc
from app.services.notify.scheduled import follow_up_reminders
from tests.conftest import login, make_user

MAILBOX = {"host": "smtp.example.com", "port": 587, "security": "starttls", "username": "me@shop.example",
           "password": "Very-Secret-Pass-123", "from_name": "My Shop", "from_email": "me@shop.example"}


@pytest.fixture
def sent(monkeypatch):
    """A mocked SMTP server: every message lands here, nothing touches the network."""
    box: list[tuple] = []

    def fake_send(msg, cfg=None):
        box.append((msg, cfg))

    async def public(host):
        return ["93.184.216.34"]

    monkeypatch.setattr(mailer, "_send_sync", fake_send)
    monkeypatch.setattr(mail, "public_addresses", public)
    return box


async def _lead(db, ws_id, *, status="new", email="owner@lead.example", phone="+966500000009", **kw):
    b = Business(workspace_id=ws_id, name="Lead Co", normalized_name="lead co", crm_status=status, **kw)
    db.add(b)
    await db.flush()
    contacts = {}
    if email:
        contacts["email"] = BusinessContact(business_id=b.id, type="email", value=email,
                                            normalized_value=email.lower(), source_provider="website")
    if phone:
        contacts["whatsapp"] = BusinessContact(business_id=b.id, type="whatsapp", value=phone,
                                               normalized_value=phone, source_provider="website")
    db.add_all(contacts.values())
    await db.commit()
    return b, contacts


async def _fresh(db, b):
    await db.refresh(b)
    return b


async def _activities(db, b, kind=None):
    stmt = select(OutreachActivity).where(OutreachActivity.business_id == b.id)
    if kind:
        stmt = stmt.where(OutreachActivity.type == kind)
    return list(await db.scalars(stmt))


async def _connect(client):
    r = await client.put("/api/v1/outreach/mailbox", json=MAILBOX)
    assert r.status_code == 200, r.text
    return r


async def _verified(client, sent):
    """The mailbox passed its test message: emails may be approved."""
    await _connect(client)
    r = await client.post("/api/v1/outreach/mailbox/test")
    assert r.status_code == 200, r.text
    sent.clear()


# An email to a lead who already replied skips the queue: it leaves during the request (test_outreach_queue.py has
# the queue itself).
REPLIED = {"status": "replied"}


# ---------------------------------------------------------------- logging (WhatsApp, reply, call)


async def test_whatsapp_log_moves_new_to_contacted_with_a_follow_up(client, db, owner):
    b, c = await _lead(db, owner[1].id)
    r = await client.post(f"/api/v1/leads/{b.id}/outreach/log",
                          json={"type": "sent_whatsapp", "contact_id": str(c["whatsapp"].id)})
    assert r.status_code == 201, r.text
    assert r.json()["crm_status"] == "contacted"
    b = await _fresh(db, b)
    now = datetime.now(UTC)
    assert b.crm_status == "contacted" and abs((b.last_contacted_at - now).total_seconds()) < 60
    assert abs((b.follow_up_at - (now + timedelta(days=3))).total_seconds()) < 60
    [a] = await _activities(db, b, "sent_whatsapp")
    assert a.payload == {"channel": "whatsapp", "contact_id": str(c["whatsapp"].id), "draft_id": None,
                         "to": "+966500000009"}
    assert [x.payload for x in await _activities(db, b, "status_change")] == [{"from": "new", "to": "contacted"}]


async def test_follow_up_days_are_the_customers_choice(client, db, owner):
    b, _ = await _lead(db, owner[1].id)
    await client.post(f"/api/v1/leads/{b.id}/outreach/log", json={"type": "call", "follow_up_days": 7})
    b = await _fresh(db, b)
    assert (b.follow_up_at - b.last_contacted_at).days == 7
    await client.post(f"/api/v1/leads/{b.id}/outreach/log", json={"type": "call", "follow_up_days": 0})
    assert (await _fresh(db, b)).follow_up_at is None
    # The date can also be set by hand from the lead page.
    when = (datetime.now(UTC) + timedelta(days=10)).replace(microsecond=0)
    assert (await client.patch(f"/api/v1/leads/{b.id}", json={"follow_up_at": when.isoformat()})).status_code == 200
    assert (await _fresh(db, b)).follow_up_at == when


async def test_reply_marks_replied_and_clears_the_follow_up(client, db, owner):
    b, _ = await _lead(db, owner[1].id, status="contacted", follow_up_at=datetime.now(UTC))
    r = await client.post(f"/api/v1/leads/{b.id}/outreach/log", json={"type": "replied"})
    assert r.status_code == 201 and r.json()["crm_status"] == "replied"
    assert (await _fresh(db, b)).follow_up_at is None


async def test_later_statuses_are_never_moved_back(client, db, owner):
    b, _ = await _lead(db, owner[1].id, status="meeting_scheduled")
    await client.post(f"/api/v1/leads/{b.id}/outreach/log", json={"type": "sent_whatsapp"})
    await client.post(f"/api/v1/leads/{b.id}/outreach/log", json={"type": "replied"})
    assert (await _fresh(db, b)).crm_status == "meeting_scheduled"


async def test_email_results_cannot_be_logged_by_hand(client, db, owner):
    b, _ = await _lead(db, owner[1].id)
    for kind in ("sent_email", "email_failed", "anything"):
        r = await client.post(f"/api/v1/leads/{b.id}/outreach/log", json={"type": kind})
        assert r.status_code == 422


async def test_log_refused_for_do_not_contact_and_suppressed_contacts(client, db, owner):
    b, c = await _lead(db, owner[1].id, status="do_not_contact")
    r = await client.post(f"/api/v1/leads/{b.id}/outreach/log", json={"type": "sent_whatsapp"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "do_not_contact"
    b2, c2 = await _lead(db, owner[1].id, phone="+966500000077")
    await client.post("/api/v1/suppression", json={"kind": SuppressionKind.PHONE.value, "value": "+966500000077"})
    r = await client.post(f"/api/v1/leads/{b2.id}/outreach/log",
                          json={"type": "sent_whatsapp", "contact_id": str(c2["whatsapp"].id)})
    assert r.status_code == 409 and r.json()["error"]["code"] == "suppressed"
    assert await _activities(db, b, "sent_whatsapp") == [] and await _activities(db, b2, "sent_whatsapp") == []


# ---------------------------------------------------------------- isolation and roles


async def test_viewer_cannot_log_send_or_change_the_mailbox(app, db, owner, sent):
    b, c = await _lead(db, owner[1].id)
    viewer, _ = await make_user(db, role=Role.VIEWER, workspace=owner[1])
    v = await login(app, viewer.email)
    assert (await v.post(f"/api/v1/leads/{b.id}/outreach/log", json={"type": "call"})).status_code == 403
    r = await v.post(f"/api/v1/leads/{b.id}/outreach/email",
                     json={"contact_id": str(c["email"].id), "subject": "Hi", "body": "Hello"})
    assert r.status_code == 403
    assert (await v.put("/api/v1/outreach/mailbox", json=MAILBOX)).status_code == 403
    assert (await v.get("/api/v1/outreach/mailbox")).status_code == 200  # reading the (password-free) view is fine
    await v.aclose()
    assert sent == [] and await _activities(db, b) == []


async def test_other_workspaces_cannot_touch_a_lead_or_borrow_its_contacts(app, client, db, owner, sent):
    b, c = await _lead(db, owner[1].id)
    other, other_ws = await make_user(db)
    o = await login(app, other.email)
    await _connect(o)
    assert (await o.post(f"/api/v1/leads/{b.id}/outreach/log", json={"type": "call"})).status_code == 404
    r = await o.post(f"/api/v1/leads/{b.id}/outreach/email",
                     json={"contact_id": str(c["email"].id), "subject": "Hi", "body": "Hello"})
    assert r.status_code == 404
    # A contact of someone else's lead cannot be used on one's own lead either.
    mine, _ = await _lead(db, other_ws.id)
    r = await o.post(f"/api/v1/leads/{mine.id}/outreach/email",
                     json={"contact_id": str(c["email"].id), "subject": "Hi", "body": "Hello"})
    assert r.status_code == 404
    await o.aclose()
    assert sent == []


async def test_follow_ups_due_lists_only_this_workspaces_open_due_leads(app, client, db, owner):
    now = datetime.now(UTC)
    due, _ = await _lead(db, owner[1].id, status="contacted", follow_up_at=now - timedelta(hours=1))
    await _lead(db, owner[1].id, status="contacted", follow_up_at=now + timedelta(days=2))  # not yet
    await _lead(db, owner[1].id, status="won", follow_up_at=now - timedelta(days=1))  # closed
    _, other_ws = await make_user(db)
    await _lead(db, other_ws.id, status="contacted", follow_up_at=now - timedelta(days=1))
    r = (await client.get("/api/v1/outreach/follow-ups")).json()
    assert [x["id"] for x in r["items"]] == [str(due.id)] and r["items"][0]["follow_up_at"]
    listed = (await client.get("/api/v1/leads", params={"follow_up_due": True})).json()
    assert [x["id"] for x in listed["items"]] == [str(due.id)]


# ---------------------------------------------------------------- the customer's mailbox


async def test_mailbox_password_is_never_returned(client, db, owner):
    r = await _connect(client)
    assert MAILBOX["password"] not in r.text and r.json()["password_set"] is True
    got = await client.get("/api/v1/outreach/mailbox")
    assert MAILBOX["password"] not in got.text and "password" not in got.json()
    assert got.json()["connected"] is True and got.json()["host"] == "smtp.example.com"
    # Saving again without a password keeps the stored one; it is stored encrypted, not in clear.
    r = await client.put("/api/v1/outreach/mailbox", json={**MAILBOX, "password": "", "from_name": "Shop 2"})
    assert r.json()["password_set"] is True and r.json()["from_name"] == "Shop 2"
    row = await db.scalar(select(ProviderConfiguration).where(
        ProviderConfiguration.workspace_id == owner[1].id, ProviderConfiguration.provider_key == mail.KEY))
    assert MAILBOX["password"] not in (row.encrypted_credentials or "")
    assert (await mail.stored(db, owner[1].id))["password"] == MAILBOX["password"]


async def test_mailbox_rejects_non_smtp_ports(client):
    r = await client.put("/api/v1/outreach/mailbox", json={**MAILBOX, "port": 6379})
    assert r.status_code == 422 and r.json()["error"]["code"] == "smtp_port"


async def test_never_falls_back_to_the_platform_mailbox(client, db, owner, sent):
    """A platform-wide outreach_smtp row exists, but a workspace without its own mailbox cannot send through it."""
    await provider_svc.save_credentials(db, None, mail.KEY, {k: str(v) for k, v in MAILBOX.items()})
    await db.commit()
    try:
        creds, source = await provider_svc.credentials_for(db, owner[1].id, mail.KEY, workspace_only=True)
        assert creds == {} and source is None
        # The ordinary read would have fallen back: this is exactly what workspace_only prevents.
        assert (await provider_svc.credentials_for(db, owner[1].id, mail.KEY))[1] == "platform"
        assert (await client.get("/api/v1/outreach/mailbox")).json()["connected"] is False
        b, c = await _lead(db, owner[1].id)
        r = await client.post(f"/api/v1/leads/{b.id}/outreach/email",
                              json={"contact_id": str(c["email"].id), "subject": "Hi", "body": "Hello"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "no_mailbox"
        assert (await client.post("/api/v1/outreach/mailbox/test")).json()["error"]["code"] == "no_mailbox"
        assert sent == []
    finally:
        row = await db.scalar(select(ProviderConfiguration).where(
            ProviderConfiguration.workspace_id.is_(None), ProviderConfiguration.provider_key == mail.KEY))
        await db.delete(row)
        await db.commit()


# ---------------------------------------------------------------- sending one email


async def test_email_is_sent_from_the_customers_mailbox_and_recorded(client, db, owner, sent):
    b, c = await _lead(db, owner[1].id, **REPLIED)
    await _verified(client, sent)
    r = await client.post(f"/api/v1/leads/{b.id}/outreach/email", json={
        "contact_id": str(c["email"].id), "subject": "Quick idea\nBcc: x@evil.example", "body": "مرحباً، لدينا فكرة."})
    assert r.status_code == 201, r.text
    [(msg, cfg)] = sent
    assert cfg.host == "smtp.example.com" and cfg.pinned_ip == "93.184.216.34" and cfg.password == MAILBOX["password"]
    assert msg["From"] == "My Shop <me@shop.example>" and msg["To"] == "owner@lead.example"
    assert msg["Subject"] == "Quick idea Bcc: x@evil.example" and msg["Bcc"] is None  # no header injection
    body = msg.get_content()
    assert body.startswith("مرحباً، لدينا فكرة.") and mail.OPT_OUT["ar"] in body
    assert msg["List-Unsubscribe"] == "<mailto:me@shop.example?subject=unsubscribe>"
    b = await _fresh(db, b)
    assert b.crm_status == "replied" and b.follow_up_at is not None
    [a] = await _activities(db, b, "sent_email")
    assert a.payload["to"] == "owner@lead.example" and a.payload["message_id"] == msg["Message-ID"]
    assert a.payload["channel"] == "email" and a.payload["contact_id"] == str(c["email"].id)


def test_opt_out_line_is_added_once():
    assert mail.with_opt_out("Hello there").endswith(mail.OPT_OUT["en"])
    already = 'Hi\n\nIf you\'d prefer not to hear from us, just reply "unsubscribe".'
    assert mail.with_opt_out(already) == already
    assert mail.with_opt_out("مرحبا").endswith(mail.OPT_OUT["ar"])


def test_opt_out_line_is_not_skipped_by_a_word_in_the_text():
    """"إلغاء" or "unsubscribe" used for something else is not an opt-out offer: the line is still added."""
    ar = "يمكنكم إلغاء الحجز في أي وقت."
    assert mail.with_opt_out(ar).endswith(mail.OPT_OUT["ar"])
    en = "Our app lets your customers unsubscribe from reminders."
    assert mail.with_opt_out(en).endswith(mail.OPT_OUT["en"])


def test_only_one_bare_address_reaches_the_to_header():
    assert mail.safe_address(" owner@lead.example ") == "owner@lead.example"
    for bad in ("a@b.example\r\nBcc: x@evil.example", "a@b.example, c@d.example", "Name <a@b.example>",
                "no-at-sign", "a@b"):
        assert mail.safe_address(bad) is None


async def test_contact_value_with_a_line_break_is_never_sent(client, db, owner, sent):
    b, c = await _lead(db, owner[1].id, email="x@lead.example\nBcc: spy@evil.example")
    await _verified(client, sent)
    r = await client.post(f"/api/v1/leads/{b.id}/outreach/email",
                          json={"contact_id": str(c["email"].id), "subject": "Hi\r\nBcc: spy@evil.example",
                                "body": "Hello"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_email"
    assert sent == []


async def test_subject_line_breaks_cannot_add_headers(client, db, owner, sent):
    b, c = await _lead(db, owner[1].id, **REPLIED)
    await _verified(client, sent)
    r = await client.post(f"/api/v1/leads/{b.id}/outreach/email",
                          json={"contact_id": str(c["email"].id), "subject": "Hi\r\nBcc: spy@evil.example",
                                "body": "Hello"})
    assert r.status_code == 201, r.text
    [(msg, _)] = sent
    assert msg["Bcc"] is None and "\n" not in msg["Subject"] and "\r" not in msg["Subject"]


async def test_mailbox_name_with_a_line_break_is_refused(client):
    r = await client.put("/api/v1/outreach/mailbox", json={**MAILBOX, "from_name": "Shop\r\nBcc: spy@evil.example"})
    assert r.status_code == 422


async def test_email_refused_for_suppressed_invalid_or_do_not_contact(client, db, owner, sent):
    await _verified(client, sent)
    body = {"subject": "Hi", "body": "Hello"}
    dnc, c1 = await _lead(db, owner[1].id, status="do_not_contact", email="a@one.example")
    r = await client.post(f"/api/v1/leads/{dnc.id}/outreach/email", json={**body, "contact_id": str(c1["email"].id)})
    assert r.status_code == 409 and r.json()["error"]["code"] == "do_not_contact"

    b2, c2 = await _lead(db, owner[1].id, email="blocked@two.example")
    await client.post("/api/v1/suppression", json={"kind": "email", "value": "blocked@two.example"})
    r = await client.post(f"/api/v1/leads/{b2.id}/outreach/email", json={**body, "contact_id": str(c2["email"].id)})
    assert r.status_code == 409 and r.json()["error"]["code"] == "suppressed"

    b3, c3 = await _lead(db, owner[1].id, email="gone@three.example")
    c3["email"].verification_status = "invalid"
    await db.commit()
    r = await client.post(f"/api/v1/leads/{b3.id}/outreach/email", json={**body, "contact_id": str(c3["email"].id)})
    assert r.status_code == 409 and r.json()["error"]["code"] == "invalid_contact"

    r = await client.post(f"/api/v1/leads/{b3.id}/outreach/email",
                          json={**body, "contact_id": str(c3["whatsapp"].id)})
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_email"
    assert sent == []
    for lead in (dnc, b2, b3):
        assert await _activities(db, lead, "sent_email") == []


async def test_failed_send_is_recorded_and_changes_nothing_else(client, db, owner, monkeypatch, sent):
    def refuse(msg, cfg=None):
        raise smtplib.SMTPAuthenticationError(535, b"5.7.8 bad credentials for me@shop.example pass=xyz")

    await _verified(client, sent)
    monkeypatch.setattr(mailer, "_send_sync", refuse)
    b, c = await _lead(db, owner[1].id, **REPLIED)
    r = await client.post(f"/api/v1/leads/{b.id}/outreach/email",
                          json={"contact_id": str(c["email"].id), "subject": "Hi", "body": "Hello"})
    assert r.status_code == 502 and r.json()["error"]["code"] == "send_failed"
    assert r.json()["error"]["details"] == {"reason": "auth"} and "pass=xyz" not in r.text
    b = await _fresh(db, b)
    assert b.crm_status == "replied" and b.last_contacted_at is None and b.follow_up_at is None
    [a] = await _activities(db, b, "email_failed")
    assert a.payload["reason"] == "auth" and a.payload["to"] == "owner@lead.example"


async def test_internal_smtp_hosts_are_refused(client, db, owner, monkeypatch):
    """The real public-address check (no mock): a mailbox pointing at the server's own network is never dialled."""
    calls = []
    monkeypatch.setattr(mailer, "_send_sync", lambda msg, cfg=None: calls.append(cfg))
    await client.put("/api/v1/outreach/mailbox", json={**MAILBOX, "host": "127.0.0.1"})
    r = await client.post("/api/v1/outreach/mailbox/test")
    assert r.status_code == 502 and r.json()["error"]["details"] == {"reason": "host"}
    assert calls == []


@pytest.fixture
async def daily_limit(db):
    s = await credit_svc.platform_settings(db)
    before = s.outreach_daily_limit
    await db.commit()  # on an empty database the row was just made: an open transaction would block the API

    async def set_(n):
        s.outreach_daily_limit = n
        await db.commit()

    yield set_
    await db.refresh(s)  # the API may have changed it: a stale copy would see nothing to save
    s.outreach_daily_limit = before
    await db.commit()


async def test_daily_limit_per_workspace(client, db, owner, sent, daily_limit):
    await daily_limit(2)
    await _verified(client, sent)
    codes = []
    for i in range(3):
        b, c = await _lead(db, owner[1].id, email=f"x{i}@lead.example", **REPLIED)
        r = await client.post(f"/api/v1/leads/{b.id}/outreach/email",
                              json={"contact_id": str(c["email"].id), "subject": "Hi", "body": "Hello"})
        codes.append((r.status_code, r.json().get("error", {}).get("code")))
    assert codes == [(201, None), (201, None), (429, "daily_limit")] and len(sent) == 2


async def test_concurrent_sends_cannot_pass_the_daily_limit_together(client, db, owner, sent, daily_limit,
                                                                     monkeypatch):
    """Four requests at once with one email left today: exactly one is sent (one send at a time per workspace)."""
    import asyncio
    import time

    from app.core.db import get_engine

    if get_engine().dialect.name != "postgresql":
        pytest.skip("the per-workspace send lock is a PostgreSQL advisory lock")

    def slow_send(msg, cfg=None):
        time.sleep(0.3)  # the SMTP conversation: long enough for the others to reach the count
        sent.append((msg, cfg))

    await _verified(client, sent)
    monkeypatch.setattr(mailer, "_send_sync", slow_send)
    await daily_limit(1)
    leads = [await _lead(db, owner[1].id, email=f"c{i}@lead.example", **REPLIED) for i in range(4)]
    results = await asyncio.gather(*(
        client.post(f"/api/v1/leads/{b.id}/outreach/email",
                    json={"contact_id": str(c["email"].id), "subject": "Hi", "body": "Hello"})
        for b, c in leads
    ))
    assert sorted(r.status_code for r in results) == [201, 429, 429, 429]
    assert len(sent) == 1


async def test_per_minute_limit(client, db, owner, sent, daily_limit):
    await daily_limit(1000)
    await _verified(client, sent)
    statuses = []
    for i in range(mail.PER_MINUTE + 1):
        b, c = await _lead(db, owner[1].id, email=f"m{i}@lead.example", **REPLIED)
        r = await client.post(f"/api/v1/leads/{b.id}/outreach/email",
                              json={"contact_id": str(c["email"].id), "subject": "Hi", "body": "Hello"})
        statuses.append(r.status_code)
    assert statuses == [201] * mail.PER_MINUTE + [429] and len(sent) == mail.PER_MINUTE


async def test_admin_sets_the_daily_limit(app, platform_admin, daily_limit):
    c = await login(app, platform_admin[0].email)
    s = (await c.get("/api/v1/admin/settings")).json()
    r = await c.put("/api/v1/admin/settings", json={**s, "outreach_daily_limit": 12})
    assert r.status_code == 200 and (await c.get("/api/v1/admin/settings")).json()["outreach_daily_limit"] == 12
    await c.aclose()


async def test_test_email_goes_to_the_user_from_their_mailbox(client, owner, sent):
    await _connect(client)
    r = await client.post("/api/v1/outreach/mailbox/test")
    assert r.status_code == 200, r.text
    [(msg, cfg)] = sent
    assert msg["To"] == owner[0].email and cfg.host == "smtp.example.com"


def test_smtp_connection_dials_the_pinned_address(monkeypatch):
    """The real send path dials the checked IP while TLS keeps verifying against the host name."""
    seen = []

    def socket_(self, host, port, timeout):
        seen.append((host, port, self._host))
        raise ConnectionRefusedError

    monkeypatch.setattr(smtplib.SMTP, "_get_socket", socket_)
    cfg = mailer.SmtpConfig(host="smtp.example.com", port=587, security="starttls", username=None, password=None,
                            from_addr="me@shop.example", pinned_ip="93.184.216.34")
    with pytest.raises(ConnectionRefusedError):
        mailer._send_sync(EmailMessage(), cfg)
    assert seen == [("93.184.216.34", 587, "smtp.example.com")]


# ---------------------------------------------------------------- the daily follow-up reminder


async def test_one_follow_up_notification_per_workspace_per_day(db, owner):
    now = datetime.now(UTC)
    for _ in range(3):
        await _lead(db, owner[1].id, status="contacted", follow_up_at=now - timedelta(hours=2))
    await follow_up_reminders(db)
    await follow_up_reminders(db)  # the beat may run twice: still one
    rows = list(await db.scalars(select(Notification).where(
        Notification.workspace_id == owner[1].id, Notification.kind == "follow_up_due")))
    assert len(rows) == 1 and rows[0].params.get("count") == 3


async def test_no_follow_up_notification_without_due_leads(db):
    _, ws = await make_user(db)
    await _lead(db, ws.id, status="contacted", follow_up_at=datetime.now(UTC) + timedelta(days=1))
    await follow_up_reminders(db)
    assert not list(await db.scalars(select(Notification).where(
        Notification.workspace_id == ws.id, Notification.kind == "follow_up_due")))
