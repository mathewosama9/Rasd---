"""Webhooks: signed outbound events (n8n / Zapier / Make / any CRM), retries, isolation, and the inbound route.

The HTTP side is always a mock transport: no test sends a real request.
"""

import asyncio
import importlib.util
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from app.core import safe_http
from app.core.crypto import encrypt_secret
from app.core.db import get_engine, get_sessionmaker
from app.models import (
    Business,
    BusinessContact,
    Campaign,
    LeadNote,
    Notification,
    OutreachActivity,
    ProviderConfiguration,
    WebhookDelivery,
    WebhookEndpoint,
)
from app.models.enums import Role
from app.services import webhooks as svc
from tests.conftest import login, make_user

URL = "https://hooks.example.com/rasd"
PRIVATE_HOSTS = {"internal.example.com"}  # resolves to a private address in these tests


@pytest.fixture(autouse=True)
def dns(monkeypatch):
    """Public hosts resolve to a public address; PRIVATE_HOSTS to 10.0.0.5 (refused, as the real check would)."""

    async def public(host):
        if host in PRIVATE_HOSTS:
            raise safe_http.UnsafeURLError(f"Host {host} resolves to a non-public address")
        return ["93.184.216.34"]

    monkeypatch.setattr(safe_http, "public_addresses", public)


@pytest.fixture(autouse=True)
async def _quiet_outbox(db):
    """Deliveries left pending by earlier tests (other workspaces) must not be sent during this one."""
    from sqlalchemy import update

    await db.execute(update(WebhookDelivery).where(WebhookDelivery.status == "pending").values(status="failed"))
    await db.commit()


@pytest.fixture
def receiver(monkeypatch):
    """A mocked receiver: records every request and answers with `receiver.status` (default 200)."""

    class Receiver:
        status = 200
        requests: list[httpx.Request] = []

    rec = Receiver()
    rec.requests = []

    def handle(request: httpx.Request) -> httpx.Response:
        rec.requests.append(request)
        return httpx.Response(rec.status, text="ok")

    monkeypatch.setattr(svc, "_transport", lambda: httpx.MockTransport(handle))
    return rec


async def _endpoint(db, ws_id, events=svc.EVENTS, url=URL):
    e = WebhookEndpoint(workspace_id=ws_id, url=url, events=list(events), active=True)
    secret = svc.set_secret(e)
    db.add(e)
    await db.commit()
    return e, secret


async def _lead(db, ws_id, **kw):
    kw.setdefault("normalized_domain", "lead.example")
    b = Business(workspace_id=ws_id, name="Lead Co", normalized_name="lead co", website_url="https://lead.example",
                 city="Riyadh", country="SA", industry="dental_clinics", latest_score=81, latest_priority="high", **kw)
    db.add(b)
    await db.flush()
    db.add_all([
        BusinessContact(business_id=b.id, type="email", value="info@lead.example",
                        normalized_value="info@lead.example",
                        source_provider="google_maps", source_url="https://maps.example/x",
                        verification_status="verified"),
        BusinessContact(business_id=b.id, type="phone", value="+966500000001", normalized_value="+966500000001",
                        source_provider="brave", verification_status="discovered"),
        BusinessContact(business_id=b.id, type="email", value="gone@lead.example",
                        normalized_value="gone@lead.example",
                        source_provider="hunter", verification_status="invalid"),
        BusinessContact(business_id=b.id, type="person", value="sara@lead.example",
                        normalized_value="sara@lead.example",
                        person_name="Sara Ali", person_role="Owner", source_provider="apollo",
                        verification_status="verified"),
        BusinessContact(business_id=b.id, type="person", value="omar@lead.example",
                        normalized_value="omar@lead.example",
                        person_name="Omar Unverified", person_role="CEO", source_provider="lusha",
                        verification_status="unverified"),
        BusinessContact(business_id=b.id, type="email", value="omar.direct@lead.example",
                        normalized_value="omar.direct@lead.example", person_name="Omar Unverified",
                        source_provider="lusha", verification_status="discovered"),
    ])
    await db.commit()
    return b


async def _deliveries(db, endpoint_id=None):
    stmt = select(WebhookDelivery).order_by(WebhookDelivery.created_at)
    if endpoint_id:
        stmt = stmt.where(WebhookDelivery.endpoint_id == endpoint_id)
    return list(await db.scalars(stmt))


async def _due_now(db, endpoint_id):
    for d in await _deliveries(db, endpoint_id):
        if d.status == svc.PENDING:
            d.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()


def _signed(secret: str, body: dict, ts: int | None = None) -> tuple[bytes, dict]:
    raw = json.dumps(body).encode()
    stamp = str(ts if ts is not None else int(time.time()))
    return raw, {"Content-Type": "application/json", "X-Rasd-Timestamp": stamp,
                 "X-Rasd-Signature": svc.sign(secret, stamp, raw)}


# ---------------------------------------------------------------- signatures


def test_signature_is_hmac_of_timestamp_dot_body():
    import hashlib
    import hmac

    expected = "sha256=" + hmac.new(b"s3cret", b"1700000000.{}", hashlib.sha256).hexdigest()
    assert svc.sign("s3cret", "1700000000", b"{}") == expected
    svc.verify("s3cret", "1700000000", b"{}", expected, now=1700000100)


@pytest.mark.parametrize(
    ("secret", "ts", "sig", "code"),
    [
        ("s3cret", "1700000000", "sha256=" + "0" * 64, "invalid_signature"),
        ("other", "1700000000", None, "invalid_signature"),
        ("s3cret", "1699999000", None, "stale_timestamp"),  # 1000 s before "now"
        ("s3cret", "not-a-number", None, "invalid_signature"),
        ("s3cret", None, None, "invalid_signature"),
    ],
)
def test_wrong_or_stale_signatures_are_rejected(secret, ts, sig, code):
    good = svc.sign("s3cret", ts or "0", b"{}")
    with pytest.raises(svc.WebhookError) as err:
        svc.verify(secret, ts, b"{}", sig or good, now=1700000000)
    assert err.value.code == code


# ---------------------------------------------------------------- managing endpoints


async def test_secret_is_shown_once_and_stored_encrypted(client, db, owner):
    r = await client.post("/api/v1/webhooks", json={"url": URL, "events": ["lead.qualified", "campaign.finished"]})
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["secret"].startswith("whsec_") and data["inbound_url"].endswith(f"/api/v1/hooks/{data['id']}")
    e = await db.get(WebhookEndpoint, uuid.UUID(data["id"]))
    assert data["secret"] not in e.encrypted_secret and svc.secret_of(e) == data["secret"]
    listed = (await client.get("/api/v1/webhooks")).json()
    assert "secret" not in listed[0] and data["secret"] not in json.dumps(listed)
    rotated = (await client.post(f"/api/v1/webhooks/{data['id']}/secret")).json()["secret"]
    assert rotated != data["secret"]
    await db.refresh(e)
    assert svc.secret_of(e) == rotated


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/hook",
        "http://10.0.0.5/hook",
        "http://169.254.169.254/latest/meta-data",
        "http://localhost:5678/webhook",
        "http://n8n.internal/webhook",
        "https://internal.example.com/hook",  # a public-looking name that resolves to a private address
        "ftp://hooks.example.com/x",
        "https://user:pass@hooks.example.com/x",
        "https://hooks.example.com:6379/x",
    ],
)
async def test_internal_or_private_urls_are_refused_when_added(client, url):
    r = await client.post("/api/v1/webhooks", json={"url": url, "events": ["lead.qualified"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsafe_url", r.text


async def test_unknown_events_are_refused(client):
    r = await client.post("/api/v1/webhooks", json={"url": URL, "events": ["lead.deleted"]})
    assert r.status_code == 422


async def test_only_owners_and_admins_manage_integrations(app, db, owner):
    for role in (Role.VIEWER, Role.ANALYST):
        user, _ = await make_user(db, role=role, workspace=owner[1])
        c = await login(app, user.email)
        assert (await c.get("/api/v1/webhooks")).status_code == 403
        assert (await c.post("/api/v1/webhooks", json={"url": URL, "events": ["lead.qualified"]})).status_code == 403
        await c.aclose()
    admin, _ = await make_user(db, role=Role.ADMIN, workspace=owner[1])
    c = await login(app, admin.email)
    assert (await c.post("/api/v1/webhooks", json={"url": URL, "events": ["lead.qualified"]})).status_code == 201
    await c.aclose()


async def test_another_workspace_cannot_see_or_touch_an_endpoint(app, db, owner):
    e, _ = await _endpoint(db, owner[1].id)
    other, _ = await make_user(db)
    c = await login(app, other.email)
    assert (await c.get("/api/v1/webhooks")).json() == []
    for method, path in (("patch", ""), ("delete", ""), ("post", "/secret"), ("post", "/test"),
                         ("get", "/deliveries")):
        kw = {"json": {"active": False}} if method == "patch" else {}
        r = await getattr(c, method)(f"/api/v1/webhooks/{e.id}{path}", **kw)
        assert r.status_code == 404, (method, path, r.status_code)
    await c.aclose()


# ---------------------------------------------------------------- emitting and payloads


async def test_lead_qualified_is_queued_once_per_lead_without_sources_or_costs(db, owner):
    e, _ = await _endpoint(db, owner[1].id)
    b = await _lead(db, owner[1].id)
    assert await svc.lead_qualified(db, b) == 1
    await db.commit()
    assert await svc.lead_qualified(db, b) == 0  # re-scored in a later search: not sent again
    await db.commit()
    [d] = await _deliveries(db, e.id)
    lead = d.payload["lead"]
    assert set(lead) == {"id", "name", "website", "city", "country", "industry", "contacts", "decision_maker",
                         "score", "priority", "crm_status", "follow_up_at", "url"}
    assert lead["url"].endswith(f"/app/leads/{b.id}")
    assert {c["value"] for c in lead["contacts"]} == {"info@lead.example", "+966500000001"}  # invalid one left out
    assert lead["decision_maker"]["name"] == "Sara Ali"  # verified only; the unverified person is not there
    assert lead["decision_maker"]["contacts"] == [
        {"type": "email", "value": "sara@lead.example", "verification_status": "verified"}
    ]
    text = json.dumps(svc.body_of(d).decode()).lower()
    for word in ("google_maps", "brave", "hunter", "apollo", "lusha", "maps.example", "source", "usd", "cost",
                 "omar"):
        assert word not in text, word


async def test_demo_leads_never_leave_the_platform(db, owner):
    e, _ = await _endpoint(db, owner[1].id)
    b = await _lead(db, owner[1].id, is_demo=True)
    assert await svc.lead_qualified(db, b) == 0
    assert await _deliveries(db, e.id) == []


async def test_events_go_only_to_subscribed_endpoints_of_the_same_workspace(db, owner):
    mine, _ = await _endpoint(db, owner[1].id, events=["lead.qualified"])
    not_subscribed, _ = await _endpoint(db, owner[1].id, events=["campaign.finished"])
    paused, _ = await _endpoint(db, owner[1].id)
    paused.active = False
    _, other_ws = await make_user(db)
    theirs, _ = await _endpoint(db, other_ws.id)
    await db.commit()
    b = await _lead(db, owner[1].id)
    await svc.lead_qualified(db, b)
    await db.commit()
    assert len(await _deliveries(db, mine.id)) == 1
    for e in (not_subscribed, paused, theirs):
        assert await _deliveries(db, e.id) == []


async def test_platform_or_env_webhook_url_receives_nothing(db, owner, receiver, monkeypatch):
    """The old leak: a platform-wide (or env) URL used to get every workspace's campaigns."""
    platform = "https://platform-hook.example.com/all"
    db.add(ProviderConfiguration(workspace_id=None, provider_key="n8n",
                                 encrypted_credentials=encrypt_secret(json.dumps({"webhook_url": platform}))))
    await db.commit()
    monkeypatch.setenv("N8N_WEBHOOK_URL", platform)
    mine, _ = await _endpoint(db, owner[1].id, events=["campaign.finished"])
    _, other_ws = await make_user(db)
    camp = Campaign(workspace_id=other_ws.id, name="Theirs", status="completed", stats={}, settings={},
                    country="SA", industry="dental_clinics")
    db.add(camp)
    await db.commit()
    await svc.campaign_finished(db, camp)  # a workspace with no endpoint of its own
    await db.commit()
    await svc.deliver_due(db)
    assert receiver.requests == [] and await _deliveries(db, mine.id) == []
    await db.execute(ProviderConfiguration.__table__.delete().where(ProviderConfiguration.workspace_id.is_(None)))
    await db.commit()


async def test_campaign_finished_carries_counts_but_no_providers_or_costs(db, owner):
    e, _ = await _endpoint(db, owner[1].id, events=["campaign.finished"])
    camp = Campaign(workspace_id=owner[1].id, name="Dentists Riyadh", status="completed", settings={},
                    country="SA", industry="dental_clinics",
                    stats={"unique_leads": 40, "qualified": 12, "ai_provider": "anthropic", "provider_failures": 2,
                           "cost_usd": 1.25, "target": 50})
    db.add(camp)
    await db.commit()
    await svc.campaign_finished(db, camp)
    await db.commit()
    [d] = await _deliveries(db, e.id)
    assert d.payload["campaign"]["stats"] == {"target": 50, "unique_leads": 40, "qualified": 12}
    assert "anthropic" not in json.dumps(d.payload)


async def test_status_change_in_the_app_emits_lead_status_changed(client, db, owner):
    e, _ = await _endpoint(db, owner[1].id, events=["lead.status_changed"])
    b = await _lead(db, owner[1].id)
    r = await client.patch(f"/api/v1/leads/{b.id}", json={"crm_status": "qualified"})
    assert r.status_code == 200, r.text
    r = await client.post("/api/v1/leads/bulk", json={"ids": [str(b.id)], "action": "set_status", "value": "won"})
    assert r.status_code == 200, r.text
    moves = [(d.payload["from"], d.payload["to"], d.payload["via"]) for d in await _deliveries(db, e.id)]
    assert moves == [("new", "qualified", "app"), ("qualified", "won", "bulk")]


async def test_outreach_log_emits_outreach_sent_and_the_status_move(client, db, owner):
    e, _ = await _endpoint(db, owner[1].id, events=["outreach.sent", "lead.status_changed"])
    b = await _lead(db, owner[1].id)
    r = await client.post(f"/api/v1/leads/{b.id}/outreach/log", json={"type": "sent_whatsapp"})
    assert r.status_code == 201, r.text
    events = [(d.event, d.payload.get("channel") or d.payload.get("to")) for d in await _deliveries(db, e.id)]
    assert events == [("outreach.sent", "whatsapp"), ("lead.status_changed", "contacted")]


# ---------------------------------------------------------------- delivering


async def test_delivery_is_signed_and_carries_its_id(db, owner, receiver):
    e, secret = await _endpoint(db, owner[1].id)
    b = await _lead(db, owner[1].id)
    await svc.lead_qualified(db, b)
    await db.commit()
    assert (await svc.deliver_due(db))["sent"] == 1
    [req] = receiver.requests
    [d] = await _deliveries(db, e.id)
    assert req.headers["X-Rasd-Event"] == "lead.qualified" and req.headers["X-Rasd-Delivery"] == str(d.id)
    svc.verify(secret, req.headers["X-Rasd-Timestamp"], req.content, req.headers["X-Rasd-Signature"])
    body = json.loads(req.content)
    assert body["id"] == str(d.id) and body["event"] == "lead.qualified" and body["data"]["lead"]["id"] == str(b.id)
    assert d.status == "sent" and d.response_code == 200 and d.attempts == 1
    await db.refresh(e)
    assert e.last_status == "ok" and e.last_success_at is not None


async def test_failures_retry_with_backoff_then_fail(db, owner, receiver):
    receiver.status = 500
    e, _ = await _endpoint(db, owner[1].id)
    await svc.lead_qualified(db, await _lead(db, owner[1].id))
    await db.commit()
    await svc.deliver_due(db)
    [d] = await _deliveries(db, e.id)
    assert d.status == "pending" and d.attempts == 1 and d.response_code == 500 and d.last_error == "HTTP 500"
    gap = (d.next_attempt_at - datetime.now(UTC)).total_seconds()
    assert 25 <= gap <= 31
    assert (await svc.deliver_due(db)) == {"sent": 0, "retry": 0, "failed": 0}  # not due yet
    gaps = []
    for _ in range(svc.MAX_ATTEMPTS - 1):
        await _due_now(db, e.id)
        before = datetime.now(UTC)
        await svc.deliver_due(db)
        await db.refresh(d)
        gaps.append(round((d.next_attempt_at - before).total_seconds() / 30))
    assert d.status == "failed" and d.attempts == svc.MAX_ATTEMPTS
    assert gaps[:4] == [4, 16, 64, 256]  # 2 min, 8 min, 32 min, ~2 h
    assert len(receiver.requests) == svc.MAX_ATTEMPTS


async def test_endpoint_is_switched_off_after_repeated_failures_and_the_customer_told(db, owner, receiver):
    receiver.status = 503
    e, _ = await _endpoint(db, owner[1].id)
    e.consecutive_failures = svc.DISABLE_AFTER - 1
    await db.commit()
    b = await _lead(db, owner[1].id)
    await svc.lead_qualified(db, b)
    await svc.status_changed(db, b, "new", "contacted", "app")
    await db.commit()
    await svc.deliver_due(db, limit=1)
    await db.refresh(e)
    assert e.active is False and e.last_status == "disabled" and e.disabled_at is not None
    assert {d.status for d in await _deliveries(db, e.id)} == {"failed"}  # the queued one too
    note = await db.scalar(select(Notification).where(Notification.workspace_id == owner[1].id,
                                                      Notification.kind == "webhook_disabled"))
    assert note is not None and "hooks.example.com" in note.title
    # Nothing more goes to a switched-off endpoint.
    await svc.lead_qualified(db, await _lead(db, owner[1].id, normalized_domain="other.example"))
    assert len(receiver.requests) == 1


async def test_a_success_resets_the_failure_count(db, owner, receiver):
    e, _ = await _endpoint(db, owner[1].id)
    e.consecutive_failures = 7
    await db.commit()
    await svc.lead_qualified(db, await _lead(db, owner[1].id))
    await db.commit()
    await svc.deliver_due(db)
    await db.refresh(e)
    assert e.consecutive_failures == 0


async def test_delivery_to_an_address_that_turned_private_is_blocked(db, owner, receiver):
    """DNS rebinding: the host was public when added and points inside the network now. Never dialled."""
    e, _ = await _endpoint(db, owner[1].id, url="https://internal.example.com/hook")
    await svc.lead_qualified(db, await _lead(db, owner[1].id))
    await db.commit()
    await svc.deliver_due(db)
    [d] = await _deliveries(db, e.id)
    assert receiver.requests == [] and d.status == "pending" and d.last_error.startswith("blocked")


async def test_test_event_and_retry_from_settings(client, db, owner, receiver):
    e, secret = await _endpoint(db, owner[1].id)
    r = await client.post(f"/api/v1/webhooks/{e.id}/test")
    assert r.status_code == 200 and r.json()["status"] == "sent" and r.json()["event"] == "webhook.test"
    [req] = receiver.requests
    svc.verify(secret, req.headers["X-Rasd-Timestamp"], req.content, req.headers["X-Rasd-Signature"])

    receiver.status = 410
    await svc.lead_qualified(db, await _lead(db, owner[1].id))
    await db.commit()
    for _ in range(svc.MAX_ATTEMPTS):
        await _due_now(db, e.id)
        await svc.deliver_due(db)
    failed = next(d for d in await _deliveries(db, e.id) if d.event == "lead.qualified")
    await db.refresh(failed)
    assert failed.status == "failed"
    listed = (await client.get(f"/api/v1/webhooks/{e.id}/deliveries")).json()
    assert {x["status"] for x in listed} == {"sent", "failed"}
    r = await client.post(f"/api/v1/webhooks/{e.id}/deliveries/{failed.id}/retry")
    assert r.status_code == 200 and r.json()["status"] == "pending" and r.json()["attempts"] == 0


async def test_retry_is_refused_unless_failed(client, db, owner, receiver):
    e, _ = await _endpoint(db, owner[1].id)
    await svc.lead_qualified(db, await _lead(db, owner[1].id))
    await db.commit()
    [d] = await _deliveries(db, e.id)
    r = await client.post(f"/api/v1/webhooks/{e.id}/deliveries/{d.id}/retry")
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_failed"


# ---------------------------------------------------------------- inbound


@pytest.fixture
async def anon(app):
    """No session cookie, no CSRF token: the inbound route is signed instead."""
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    yield c
    await c.aclose()


async def test_inbound_updates_the_lead_and_records_it_in_the_timeline(anon, db, owner):
    e, secret = await _endpoint(db, owner[1].id, events=["lead.qualified"])
    b = await _lead(db, owner[1].id)
    raw, headers = _signed(secret, {"lead_id": str(b.id), "crm_status": "meeting_scheduled", "note": "Call booked",
                                    "follow_up_at": "2026-12-01T09:00:00Z"})
    r = await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)
    assert r.status_code == 200, r.text
    await db.refresh(b)
    assert b.crm_status == "meeting_scheduled" and b.follow_up_at == datetime(2026, 12, 1, 9, tzinfo=UTC)
    acts = list(await db.scalars(select(OutreachActivity).where(OutreachActivity.business_id == b.id)))
    change = next(a for a in acts if a.type == "status_change")
    assert change.payload["source"] == "webhook" and change.payload["to"] == "meeting_scheduled"
    assert any(a.type == "webhook_update" and a.payload["source"] == "webhook" for a in acts)
    note = await db.scalar(select(LeadNote).where(LeadNote.business_id == b.id))
    assert note.body == "Call booked"


async def test_inbound_by_domain(anon, db, owner):
    e, secret = await _endpoint(db, owner[1].id)
    b = await _lead(db, owner[1].id)
    raw, headers = _signed(secret, {"domain": "https://www.lead.example/contact", "crm_status": "replied"})
    assert (await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)).status_code == 200
    await db.refresh(b)
    assert b.crm_status == "replied"


async def test_inbound_rejects_wrong_signature_stale_timestamp_and_other_secrets(anon, db, owner):
    e, secret = await _endpoint(db, owner[1].id)
    b = await _lead(db, owner[1].id)
    body = {"lead_id": str(b.id), "crm_status": "won"}
    raw, headers = _signed("whsec_not-the-secret", body)
    r = await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_signature"
    raw, headers = _signed(secret, body, ts=int(time.time()) - 400)
    r = await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)
    assert r.status_code == 401 and r.json()["error"]["code"] == "stale_timestamp"
    raw, headers = _signed(secret, body)
    tampered = raw.replace(b"won", b"lost")
    r = await anon.post(f"/api/v1/hooks/{e.id}", content=tampered, headers=headers)
    assert r.status_code == 401
    r = await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers={"Content-Type": "application/json"})
    assert r.status_code == 401
    await db.refresh(b)
    assert b.crm_status == "new"


async def test_inbound_cannot_reach_another_workspaces_lead(anon, db, owner):
    e, secret = await _endpoint(db, owner[1].id)
    _, other_ws = await make_user(db)
    theirs = await _lead(db, other_ws.id)
    for body in ({"lead_id": str(theirs.id), "crm_status": "won"}, {"domain": "lead.example", "crm_status": "won"}):
        raw, headers = _signed(secret, body)
        r = await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)
        assert r.status_code == 404 and r.json()["error"]["code"] == "lead_not_found"
    await db.refresh(theirs)
    assert theirs.crm_status == "new"


async def test_inbound_change_is_not_echoed_back_to_its_own_endpoint(anon, db, owner):
    sender, secret = await _endpoint(db, owner[1].id, events=["lead.status_changed"])
    other, _ = await _endpoint(db, owner[1].id, events=["lead.status_changed"], url="https://crm2.example.com/in")
    b = await _lead(db, owner[1].id)
    raw, headers = _signed(secret, {"lead_id": str(b.id), "crm_status": "contacted"})
    assert (await anon.post(f"/api/v1/hooks/{sender.id}", content=raw, headers=headers)).status_code == 200
    assert await _deliveries(db, sender.id) == []
    [d] = await _deliveries(db, other.id)
    assert d.payload["via"] == "webhook" and d.payload["to"] == "contacted"


async def test_inbound_cannot_set_or_lift_do_not_contact(anon, db, owner):
    e, secret = await _endpoint(db, owner[1].id)
    b = await _lead(db, owner[1].id)
    raw, headers = _signed(secret, {"lead_id": str(b.id), "crm_status": "do_not_contact"})
    r = await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "do_not_contact_locked"
    b.crm_status = "do_not_contact"
    await db.commit()
    raw, headers = _signed(secret, {"lead_id": str(b.id), "crm_status": "contacted"})
    r = await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)
    assert r.status_code == 409
    await db.refresh(b)
    assert b.crm_status == "do_not_contact"


async def test_inbound_refused_for_a_switched_off_endpoint_and_bad_bodies(anon, db, owner):
    e, secret = await _endpoint(db, owner[1].id)
    b = await _lead(db, owner[1].id)
    raw, headers = _signed(secret, {"lead_id": str(b.id)})  # nothing to update
    r = await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_body"
    raw, headers = _signed(secret, {"lead_id": str(b.id), "crm_status": "not-a-status"})
    assert (await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)).status_code == 422
    r = await anon.post(f"/api/v1/hooks/{uuid.uuid4()}", content=raw, headers=headers)
    assert r.status_code == 404
    e.active = False
    await db.commit()
    raw, headers = _signed(secret, {"lead_id": str(b.id), "crm_status": "won"})
    r = await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)
    assert r.status_code == 403 and r.json()["error"]["code"] == "endpoint_inactive"


async def test_inbound_is_rate_limited(anon, db, owner, monkeypatch):
    e, secret = await _endpoint(db, owner[1].id)
    b = await _lead(db, owner[1].id)
    codes = []
    for i in range(62):
        raw, headers = _signed(secret, {"lead_id": str(b.id), "note": f"n{i}"})
        codes.append((await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)).status_code)
    assert codes.count(200) == 60 and codes[-1] == 429


# ---------------------------------------------------------------- data migration


def _migration():
    path = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0020_webhooks.py"
    spec = importlib.util.spec_from_file_location("m0020", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_migration_carries_workspace_urls_and_ignores_platform_ones(db, owner):
    ws = owner[1].id
    _, other_ws = await make_user(db)

    def creds(url):
        return encrypt_secret(json.dumps({"webhook_url": url}))

    db.add_all([
        ProviderConfiguration(workspace_id=ws, provider_key="n8n", encrypted_credentials=creds(URL)),
        ProviderConfiguration(workspace_id=ws, provider_key="crm_webhook", encrypted_credentials=creds(URL)),
        ProviderConfiguration(workspace_id=other_ws.id, provider_key="crm_webhook",
                              encrypted_credentials=creds("http://10.1.2.3/hook")),
        ProviderConfiguration(workspace_id=None, provider_key="n8n",
                              encrypted_credentials=creds("https://platform.example.com/all")),
    ])
    await db.commit()
    async with get_engine().begin() as conn:
        assert await conn.run_sync(_migration().carry_over) == 1
    rows = list(await db.scalars(select(WebhookEndpoint).where(WebhookEndpoint.workspace_id.in_([ws, other_ws.id]))))
    assert [(r.workspace_id, r.url, r.events, r.active) for r in rows] == [
        (ws, URL, ["lead.qualified", "campaign.finished"], True)
    ]
    assert await db.scalar(select(WebhookEndpoint.id).where(
        WebhookEndpoint.url == "https://platform.example.com/all")) is None
    assert svc.secret_of(rows[0]).startswith("whsec_")
    left = await db.scalar(select(ProviderConfiguration.id).where(
        ProviderConfiguration.provider_key.in_(["n8n", "crm_webhook"])))
    assert left is None


async def test_migration_downgrade_gives_the_urls_back(db, owner):
    ws = owner[1].id
    first, _ = await _endpoint(db, ws, events=["lead.qualified", "campaign.finished"])
    second, _ = await _endpoint(db, ws, events=["lead.qualified"], url="https://second.example.com/in")
    first.created_at = datetime.now(UTC) - timedelta(days=1)  # the Windows clock can stamp both alike
    second.created_at = datetime.now(UTC)  # newer: not chosen
    await db.commit()
    await _endpoint(db, ws, events=["lead.status_changed"], url="https://third.example.com/in")  # no old key
    async with get_engine().begin() as conn:
        assert await conn.run_sync(_migration().carry_back) >= 2
    rows = list(await db.scalars(select(ProviderConfiguration).where(ProviderConfiguration.workspace_id == ws)))
    from app.core.crypto import decrypt_secret

    got = {r.provider_key: json.loads(decrypt_secret(r.encrypted_credentials))["webhook_url"] for r in rows}
    assert got == {"n8n": URL, "crm_webhook": URL}
    await db.execute(ProviderConfiguration.__table__.delete().where(
        ProviderConfiguration.provider_key.in_(["n8n", "crm_webhook"])))
    await db.commit()


# ---------------------------------------------------------------- review fixes (concurrency, limits, replays)


def _slow_receiver(monkeypatch, status=200, delay=0.05):
    seen: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["X-Rasd-Delivery"])
        await asyncio.sleep(delay)
        return httpx.Response(status, text="ok")

    monkeypatch.setattr(svc, "_transport", lambda: httpx.MockTransport(handle))
    return seen


async def _qualified_leads(db, ws_id, n):
    for i in range(n):
        await svc.lead_qualified(db, await _lead(db, ws_id, normalized_domain=f"lead{i}.example"))
    await db.commit()


async def _fresh_deliveries(endpoint_id):
    async with get_sessionmaker()() as s:
        return list(await s.scalars(select(WebhookDelivery).where(WebhookDelivery.endpoint_id == endpoint_id)))


async def test_two_workers_never_send_the_same_delivery(db, owner, monkeypatch):
    seen = _slow_receiver(monkeypatch)
    e, _ = await _endpoint(db, owner[1].id)
    await _qualified_leads(db, owner[1].id, 6)
    async with get_sessionmaker()() as s1, get_sessionmaker()() as s2:
        a, b = await asyncio.gather(svc.deliver_due(s1), svc.deliver_due(s2))
    assert a["sent"] + b["sent"] == 6
    assert len(seen) == 6 and len(set(seen)) == 6  # each one exactly once, though both workers ran together
    assert {d.status for d in await _fresh_deliveries(e.id)} == {"sent"}


async def test_concurrent_failures_switch_the_endpoint_off_and_tell_the_customer_once(db, owner, monkeypatch):
    _slow_receiver(monkeypatch, status=500)
    e, _ = await _endpoint(db, owner[1].id)
    e.consecutive_failures = svc.DISABLE_AFTER - 2
    await db.commit()
    await _qualified_leads(db, owner[1].id, 6)
    async with get_sessionmaker()() as s1, get_sessionmaker()() as s2:
        await asyncio.gather(svc.deliver_due(s1), svc.deliver_due(s2))
    async with get_sessionmaker()() as s:
        endpoint = await s.get(WebhookEndpoint, e.id)
        assert endpoint.active is False and endpoint.last_status == "disabled"
        notes = list(await s.scalars(select(Notification).where(Notification.workspace_id == owner[1].id,
                                                                Notification.kind == "webhook_disabled")))
    assert len(notes) == 1  # one owner, one notice
    assert {d.status for d in await _fresh_deliveries(e.id)} == {"failed"}  # nothing left pending


async def test_the_same_lead_qualified_twice_at_once_queues_one_event(db, owner):
    e, _ = await _endpoint(db, owner[1].id)
    b = await _lead(db, owner[1].id)

    async def qualify(session):
        n = await svc.lead_qualified(session, await session.get(Business, b.id))
        await session.commit()
        return n

    async with get_sessionmaker()() as s1, get_sessionmaker()() as s2:
        counts = await asyncio.gather(qualify(s1), qualify(s2))  # neither raises a unique violation
    assert sum(counts) == 1 and len(await _fresh_deliveries(e.id)) == 1


async def test_a_receiver_that_never_answers_is_cut_off_at_the_deadline(db, owner, monkeypatch):
    _slow_receiver(monkeypatch, delay=30)
    monkeypatch.setattr(svc, "TIMEOUT_SECONDS", 0.3)
    e, _ = await _endpoint(db, owner[1].id)
    await _qualified_leads(db, owner[1].id, 1)
    started = time.monotonic()
    await svc.deliver_due(db)
    assert time.monotonic() - started < 3
    [d] = await _fresh_deliveries(e.id)
    assert d.status == "pending" and d.last_error == "timeout"


async def test_a_reply_body_that_drips_forever_does_not_hold_the_worker(db, owner, monkeypatch):
    class Drip(httpx.AsyncByteStream):
        async def __aiter__(self):
            while True:
                yield b"x"
                await asyncio.sleep(1)

    monkeypatch.setattr(svc, "_transport", lambda: httpx.MockTransport(lambda r: httpx.Response(200, stream=Drip())))
    await _endpoint(db, owner[1].id)
    await _qualified_leads(db, owner[1].id, 1)
    started = time.monotonic()
    assert (await svc.deliver_due(db))["sent"] == 1
    assert time.monotonic() - started < 3


def test_a_non_ascii_signature_is_just_a_wrong_one():
    with pytest.raises(svc.WebhookError) as err:
        svc.verify("s3cret", "1700000000", b"{}", "sha256=éé", now=1700000000)
    assert err.value.code == "invalid_signature"


async def test_inbound_refuses_a_replayed_request(anon, db, owner):
    e, secret = await _endpoint(db, owner[1].id)
    b = await _lead(db, owner[1].id)
    raw, headers = _signed(secret, {"lead_id": str(b.id), "crm_status": "replied"})
    assert (await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)).status_code == 200
    r = await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)  # the very same signed request
    assert r.status_code == 401 and r.json()["error"]["code"] == "replayed"
    updates = await db.scalar(select(func.count()).select_from(OutreachActivity).where(
        OutreachActivity.business_id == b.id, OutreachActivity.type == "webhook_update"))
    assert updates == 1


async def test_inbound_refuses_a_too_large_body_and_a_suspended_workspace(anon, db, owner):
    e, secret = await _endpoint(db, owner[1].id)
    b = await _lead(db, owner[1].id)
    raw, headers = _signed(secret, {"lead_id": str(b.id), "note": "x" * 20_000})
    r = await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)
    assert r.status_code == 413 and r.json()["error"]["code"] == "too_large"
    owner[1].suspended_at = datetime.now(UTC)
    await db.commit()
    raw, headers = _signed(secret, {"lead_id": str(b.id), "crm_status": "won"})
    r = await anon.post(f"/api/v1/hooks/{e.id}", content=raw, headers=headers)
    assert r.status_code == 403 and r.json()["error"]["code"] == "workspace_suspended"
    owner[1].suspended_at = None
    await db.commit()
    await db.refresh(b)
    assert b.crm_status == "new"


async def test_campaign_finished_skips_demo_searches_and_goes_once_per_run(db, owner):
    e, _ = await _endpoint(db, owner[1].id, events=["campaign.finished"])
    demo = Campaign(workspace_id=owner[1].id, name="Demo", status="completed", stats={}, settings={},
                    country="SA", industry="dental_clinics", is_demo=True)
    real = Campaign(workspace_id=owner[1].id, name="Real", status="completed", stats={}, settings={},
                    country="SA", industry="dental_clinics")
    db.add_all([demo, real])
    await db.commit()
    run_a, run_b = uuid.uuid4(), uuid.uuid4()
    assert await svc.campaign_finished(db, demo, run_a) == 0
    assert await svc.campaign_finished(db, real, run_a) == 1
    assert await svc.campaign_finished(db, real, run_a) == 0  # the worker finished the same run again
    assert await svc.campaign_finished(db, real, run_b) == 1  # a later run (a retry) is news
    await db.commit()
    assert len(await _deliveries(db, e.id)) == 2


async def test_a_test_event_does_not_relabel_a_switched_off_endpoint(client, db, owner, receiver):
    e, _ = await _endpoint(db, owner[1].id)
    e.active, e.last_status, e.consecutive_failures = False, "disabled", svc.DISABLE_AFTER
    await db.commit()
    r = await client.post(f"/api/v1/webhooks/{e.id}/test")
    assert r.status_code == 200 and r.json()["status"] == "sent"
    await db.refresh(e)
    assert e.last_status == "disabled" and e.consecutive_failures == svc.DISABLE_AFTER


def test_the_python_example_in_the_docs_verifies_our_signature():
    """docs/integrations/n8n.md: its verify() must accept what we send and refuse a tampered or stale one."""
    import re

    doc = (Path(__file__).resolve().parents[2] / "docs" / "integrations" / "n8n.md").read_text(encoding="utf-8")
    block = re.search(r"```python\n(.*?)```", doc, re.S).group(1)
    source = re.search(r"(def verify\(.*?\n)(?=\n@app)", block, re.S).group(1)
    scope = {"SECRET": b"whsec_doc-test"}
    exec("import hashlib, hmac, time\n" + source, scope)  # noqa: S102 - our own docs, in a test
    body, ts = b'{"id":"x","event":"lead.qualified"}', str(int(time.time()))
    good = svc.sign("whsec_doc-test", ts, body)
    assert scope["verify"](body, ts, good) is True
    assert scope["verify"](body + b" ", ts, good) is False
    old = str(int(time.time()) - 400)
    assert scope["verify"](body, old, svc.sign("whsec_doc-test", old, body)) is False
