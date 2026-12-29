"""Every API route, taken from the OpenAPI schema so that a new route is checked the day it is added: who may call
it without a session, who may call the admin ones, and that ids of another workspace never resolve."""

import re
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.models import (
    Business,
    BusinessContact,
    Campaign,
    CampaignSchedule,
    Notification,
    OutreachDraft,
    SuppressionEntry,
    TelegramAccount,
    TopUpRequest,
    WebhookDelivery,
    WebhookEndpoint,
)
from app.models.enums import ContactType, Role
from tests.conftest import login, make_user

V1 = "/api/v1"
# The routes that work without signing in, on purpose. Anything else must answer 401.
PUBLIC = {
    ("GET", "/health"),
    ("GET", "/meta"),  # countries and industries: no tenant data
    ("GET", "/public/trial"),
    ("GET", "/public/packages"),
    ("GET", "/public/testimonials"),
    ("GET", "/public/preview"),
    ("GET", "/public/preview/options"),
    ("POST", "/public/contact"),
    ("POST", "/auth/login"),
    ("POST", "/auth/register"),
    ("POST", "/auth/logout"),
    ("POST", "/auth/password/forgot"),
    ("POST", "/auth/password/reset"),
    ("POST", "/auth/email/verify"),
    ("POST", "/auth/impersonation/stop"),  # checks the CSRF pair and the admin's own cookie itself
    ("POST", "/hooks/{endpoint_id}"),  # signed with the endpoint's secret
    ("POST", "/notifications/unsubscribe"),  # signed token from the email
    ("POST", "/telegram/link"),  # the bot's service token
    ("POST", "/telegram/status"),  # the bot's service token
}


def _routes(app) -> list[tuple[str, str]]:
    return [
        (method.upper(), path.removeprefix(V1))
        for path, ops in app.openapi()["paths"].items()
        for method in ops
    ]


def _fill(path: str, ids: dict[str, str] | None = None) -> str:
    return V1 + re.sub(r"\{(\w+)\}", lambda m: (ids or {}).get(m[1], str(uuid.uuid4())), path)


async def test_only_the_listed_routes_answer_without_a_session(app):
    routes = _routes(app)
    assert len(routes) > 150 and set(routes) >= PUBLIC
    open_routes = []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as anon:
        for method, path in routes:
            if (method, path) in PUBLIC:
                continue
            r = await anon.request(method, _fill(path))
            if r.status_code != 401:
                open_routes.append((method, path, r.status_code))
    assert not open_routes, open_routes


async def test_admin_routes_refuse_a_workspace_owner(app, client):
    routes = [r for r in _routes(app) if r[1].startswith("/admin")]
    assert len(routes) > 30
    allowed = []
    for method, path in routes:
        r = await client.request(method, _fill(path))
        if r.status_code != 403:
            allowed.append((method, path, r.status_code))
    assert not allowed, allowed


async def test_writes_need_the_csrf_header(app, client):
    del client.headers["x-csrf-token"]
    missed = []
    for method, path in _routes(app):
        if method == "GET" or (method, path) in PUBLIC:
            continue
        r = await client.request(method, _fill(path))
        if r.status_code != 403:
            missed.append((method, path, r.status_code))
    assert not missed, missed


BODIES = {
    ("PATCH", "/leads/{lead_id}"): {"name": "Taken over"},
    ("POST", "/leads/{lead_id}/notes"): {"body": "hello"},
    ("POST", "/leads/{lead_id}/tags"): {"tag": "mine"},
    ("PATCH", "/campaigns/{campaign_id}"): {"name": "Taken over"},
    ("PUT", "/campaigns/{campaign_id}/outreach"): {"mode": "review"},
    ("PUT", "/campaigns/{campaign_id}/schedule"): {"frequency": "weekly"},
    ("POST", "/campaigns/{campaign_id}/more"): {"count": 5},
    ("PATCH", "/users/{user_id}"): {"full_name": "Taken over"},
    ("PATCH", "/contacts/{contact_id}"): {"value": "x@taken.example"},
    ("PATCH", "/outreach/drafts/{draft_id}"): {"email_subject": "Taken over"},
    ("PATCH", "/webhooks/{endpoint_id}"): {"active": False},
    ("POST", "/leads/{lead_id}/pitch"): {},
    ("POST", "/leads/{lead_id}/outreach/log"): {"type": "call"},
    ("POST", "/leads/{lead_id}/outreach/email"): {"contact_id": str(uuid.uuid4()), "subject": "s", "body": "b"},
}


@pytest.fixture
async def theirs(db) -> dict[str, str]:
    """One of everything in somebody else's workspace, by path parameter name."""
    user, ws = await make_user(db)
    campaign = Campaign(workspace_id=ws.id, created_by=user.id, name="Theirs", status="completed", country="SA",
                        city="Riyadh", industry="dental_clinics", settings={}, stats={})
    business = Business(workspace_id=ws.id, name="Their lead", normalized_name="their lead")
    endpoint = WebhookEndpoint(workspace_id=ws.id, url="https://hooks.example.com/x", encrypted_secret="x", events=[])
    db.add_all([campaign, business, endpoint])
    await db.flush()
    contact = BusinessContact(business_id=business.id, type=ContactType.EMAIL, value="a@their.example",
                              normalized_value="a@their.example", source_provider="manual")
    db.add(contact)
    await db.flush()
    rows = {
        "draft_id": OutreachDraft(business_id=business.id, contact_id=contact.id, campaign_id=campaign.id,
                                  status="pending_review", email_subject="s", email_body="b",
                                  language="ar", tone="friendly", length="short", provider="template"),
        "schedule_id": CampaignSchedule(workspace_id=ws.id, template_campaign_id=campaign.id, created_by=user.id,
                                        frequency="weekly", active=False,
                                        next_run_at=datetime.now(UTC) + timedelta(days=7), anchor_day=1),
        "entry_id": SuppressionEntry(workspace_id=ws.id, kind="email", value="b@their.example"),
        "delivery_id": WebhookDelivery(endpoint_id=endpoint.id, event="lead.qualified", payload={}, status="failed"),
        "topup_id": TopUpRequest(workspace_id=ws.id, credits=5, amount=1, currency="USD", method="instapay",
                                 status="pending", receipt_data=b"x", receipt_content_type="image/png"),
        "notification_id": Notification(workspace_id=ws.id, user_id=user.id, kind="credits_low", title="t", params={}),
        "account_id": TelegramAccount(workspace_id=ws.id, user_id=user.id,
                                      telegram_user_id=uuid.uuid4().int % 10**12, chat_id=1, status="pending"),
    }
    db.add_all(rows.values())
    await db.commit()
    ids = {k: str(v.id) for k, v in rows.items()}
    return ids | {"campaign_id": str(campaign.id), "lead_id": str(business.id), "contact_id": str(contact.id),
                  "endpoint_id": str(endpoint.id), "user_id": str(user.id)}


async def test_ids_of_another_workspace_are_not_found(app, client, theirs):
    leaks, unchecked = [], []
    for method, path in _routes(app):
        params = re.findall(r"\{(\w+)\}", path)
        if not params or params[0] not in theirs or path.startswith("/admin") or (method, path) in PUBLIC:
            continue
        r = await client.request(method, _fill(path, theirs), json=BODIES.get((method, path)))
        if r.status_code == 422:
            unchecked.append((method, path, r.json()["error"]["details"]))
        elif r.status_code not in (403, 404):
            leaks.append((method, path, r.status_code, r.text[:200]))
    assert not leaks, leaks
    assert not unchecked, unchecked


# What a viewer may still send: exports, calculations, and things about their own account only.
VIEWER_MAY = {
    ("POST", "/campaigns/estimate"),
    ("POST", "/exports/google-sheets"),
    ("POST", "/telegram/locale"),
    ("POST", "/telegram/accounts/{account_id}/revoke"),  # their own link; another's needs an admin
    ("POST", "/reviews"),
}


async def test_a_viewer_cannot_write(app, db, owner):
    viewer, _ = await make_user(db, role=Role.VIEWER, workspace=owner[1])
    c = await login(app, viewer.email)
    try:
        passed = []
        for method, path in _routes(app):
            if method == "GET" or (method, path) in PUBLIC | VIEWER_MAY:
                continue
            if path.startswith(("/auth/", "/notifications")):  # their own session and notifications
                continue
            r = await c.request(method, _fill(path))
            if r.status_code != 403:
                passed.append((method, path, r.status_code))
    finally:
        await c.aclose()
    assert not passed, "\n".join(map(str, passed))
