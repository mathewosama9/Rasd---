"""Client campaigns run on the platform admin's research settings; credit packages are bought with PayPal."""

import random
import uuid
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from app.models import Campaign, CampaignSource, CreditPackage, TopUpRequest, Workspace
from app.models.enums import ProviderStatus
from app.services import credits as credit_svc
from app.services import paypal
from app.services.providers import ProviderState
from tests.conftest import login, make_user

pytestmark = pytest.mark.managed

CAMPAIGN = {"name": "Dental Riyadh", "country": "SA", "city": "Riyadh", "industry": "dental_clinics"}


def _connected(monkeypatch, keys=("osm", "brave")):
    async def state(db, workspace_id, key):
        return ProviderState(ProviderStatus.CONNECTED if key in keys else ProviderStatus.REQUIRES_API_KEY)

    monkeypatch.setattr("app.services.providers.provider_state", state)


@pytest.fixture
async def defaults(db):
    """Admin research settings for the test; restored afterwards (platform_settings is one shared row)."""
    s = await credit_svc.platform_settings(db)
    before = dict(s.research_defaults or {})
    s.research_defaults = {"sources": ["osm", "google_maps", "brave"], "concurrency": 2, "ai_analysis": False,
                           "companies_per_target": 3, "max_budget_usd": 9.0}
    await db.commit()
    yield s
    s.research_defaults = before
    await db.commit()


async def test_client_campaign_uses_the_admin_settings_not_its_own(client, defaults, monkeypatch):
    _connected(monkeypatch)
    body = {**CAMPAIGN, "sources": [{"provider_key": "hunter"}],
            "settings": {"target_count": 10, "concurrency": 10, "ai_analysis": True, "max_runtime_minutes": 5}}
    r = await client.post("/api/v1/campaigns", json=body)
    assert r.status_code == 201, r.text
    c = r.json()
    # Only the admin's sources that are connected; the client's own pick is ignored.
    assert [s["provider_key"] for s in c["sources"]] == ["brave", "osm"] or \
        sorted(s["provider_key"] for s in c["sources"]) == ["brave", "osm"]
    # Clients see their lead count only, not the platform's settings or costs.
    assert c["settings"] == {"target_count": 10} and c["cost_ai"] == 0


async def test_stored_settings_follow_the_admin(client, db, defaults, monkeypatch):
    _connected(monkeypatch)
    r = await client.post("/api/v1/campaigns", json={**CAMPAIGN, "settings": {"target_count": 10, "concurrency": 9}})
    campaign = await db.get(Campaign, uuid.UUID(r.json()["id"]))
    await db.refresh(campaign)
    s = campaign.settings
    # 10 leads, 3 businesses screened for each.
    assert (s["concurrency"], s["ai_analysis"], s["max_companies"], s["max_budget_usd"]) == (2, False, 30, 9.0)
    assert s["max_runtime_minutes"] is None  # runs until done


async def test_client_without_connected_sources_gets_a_clear_error(client, defaults, monkeypatch):
    _connected(monkeypatch, keys=())
    r = await client.post("/api/v1/campaigns", json=CAMPAIGN)
    assert r.status_code == 503 and r.json()["error"]["code"] == "no_sources"


async def test_estimate_hides_providers_and_costs_from_clients(client, defaults, monkeypatch):
    _connected(monkeypatch)
    e = (await client.post("/api/v1/campaigns/estimate", json=CAMPAIGN)).json()
    assert e["notes"] == [] and e["providers"] == {} and e["estimated_cost_usd"] is None


# Every research setting a client could try to send, set away from the admin's values.
CLIENT_OVERRIDES = {"target_count": 10, "max_companies": 1000, "max_pages_per_site": 15, "enrichment": False,
                    "ai_analysis": True, "email_verification": True, "min_score": 0, "max_budget_usd": 1000,
                    "max_runtime_minutes": 1, "concurrency": 10, "exclude_duplicates": True,
                    "companies_per_target": 5}


def _admin_settings(target: int) -> dict:
    """What the `defaults` fixture's admin settings give for `target` leads."""
    return {"target_count": target, "max_companies": target * 3, "max_pages_per_site": 8,
            "enrichment": True, "ai_analysis": False, "email_verification": False, "min_score": 50,
            "max_budget_usd": 9.0, "max_runtime_minutes": None, "concurrency": 2, "exclude_duplicates": False,
            "companies_per_target": 3}


async def test_no_client_research_setting_or_source_survives(app, client, db, defaults, monkeypatch):
    """Web and bot alike: the sources and every settings field come from the admin; only the count is the client's."""
    from tests.test_telegram_api import bot_client, link

    _connected(monkeypatch)
    tg_id = random.randint(10**9, 2 * 10**9)  # the test database outlives a run: never reuse a chat id
    await link(app, client, tg_id)
    bot = await bot_client(app, tg_id)
    body = {**CAMPAIGN, "sources": [{"provider_key": "hunter"}, {"provider_key": "google_maps"}],
            "settings": CLIENT_OVERRIDES}
    for c in (client, bot):
        r = await c.post("/api/v1/campaigns", json=body)
        assert r.status_code == 201, r.text
        campaign = await db.get(Campaign, uuid.UUID(r.json()["id"]))
        await db.refresh(campaign, attribute_names=["settings", "sources"])
        assert sorted(s.provider_key for s in campaign.sources) == ["brave", "osm"]
        assert {k: campaign.settings[k] for k in CLIENT_OVERRIDES} == _admin_settings(10)
    await bot.aclose()


async def test_client_edit_cannot_change_sources_or_settings(client, db, defaults, monkeypatch):
    _connected(monkeypatch)
    cid = (await client.post("/api/v1/campaigns", json=CAMPAIGN)).json()["id"]
    r = await client.patch(f"/api/v1/campaigns/{cid}", json={
        "sources": [{"provider_key": "hunter"}], "settings": {**CLIENT_OVERRIDES, "target_count": 7}})
    assert r.status_code == 200, r.text
    campaign = await db.get(Campaign, uuid.UUID(cid))
    await db.refresh(campaign, attribute_names=["settings", "sources"])
    assert sorted(s.provider_key for s in campaign.sources) == ["brave", "osm"]
    assert {k: campaign.settings[k] for k in CLIENT_OVERRIDES} == _admin_settings(7)


async def test_client_own_list_is_kept_on_admin_settings(client, db, defaults, monkeypatch):
    _connected(monkeypatch)
    body = {**CAMPAIGN, "sources": [{"provider_key": "manual", "manual_urls": ["https://example.com"]},
                                    {"provider_key": "hunter"}], "settings": CLIENT_OVERRIDES}
    r = await client.post("/api/v1/campaigns", json=body)
    assert r.status_code == 201, r.text
    campaign = await db.get(Campaign, uuid.UUID(r.json()["id"]))
    await db.refresh(campaign, attribute_names=["settings", "sources"])
    assert [(s.provider_key, s.manual_urls) for s in campaign.sources] == [("manual", ["https://example.com"])]
    assert campaign.settings["concurrency"] == 2 and campaign.settings["ai_analysis"] is False


async def test_client_estimate_uses_the_admin_settings(app, db, defaults, monkeypatch):
    _connected(monkeypatch)
    user, _ = await make_user(db, billing_exempt=False)
    c = await login(app, user.email)
    e = (await c.post("/api/v1/campaigns/estimate", json={**CAMPAIGN, "settings": CLIENT_OVERRIDES})).json()
    per = (await credit_svc.platform_settings(db)).credits_per_contact
    assert e["credits_max"] == 10 * per  # one charge per lead delivered: never the screening size or margin
    await c.aclose()


async def _legacy_campaign(db, workspace_id, user_id, sources, **kw) -> Campaign:
    """A campaign stored with client-chosen sources and settings (as the bot could send before the guard)."""
    c = Campaign(workspace_id=workspace_id, created_by=user_id, name="Old", country="SA", industry="dental_clinics",
                 settings={**CLIENT_OVERRIDES, "target_count": 12}, stats={}, **kw)
    c.sources = [CampaignSource(provider_key=k, manual_urls=urls) for k, urls in sources]
    db.add(c)
    await db.commit()
    return c


async def test_client_duplicate_follows_the_admin(client, db, owner, defaults, monkeypatch):
    _connected(monkeypatch)
    old = await _legacy_campaign(db, owner[1].id, owner[0].id, [("hunter", [])])
    r = await client.post(f"/api/v1/campaigns/{old.id}/duplicate")
    assert r.status_code == 201, r.text
    copy = await db.get(Campaign, uuid.UUID(r.json()["id"]))
    await db.refresh(copy, attribute_names=["settings", "sources", "stats"])
    assert sorted(s.provider_key for s in copy.sources) == ["brave", "osm"]
    assert {k: copy.settings[k] for k in CLIENT_OVERRIDES} == _admin_settings(12)
    assert copy.stats == {"target": 12}


async def test_client_duplicate_keeps_their_own_list(client, db, owner, defaults, monkeypatch):
    _connected(monkeypatch)
    old = await _legacy_campaign(db, owner[1].id, owner[0].id, [("manual", ["https://example.com"])])
    copy_id = (await client.post(f"/api/v1/campaigns/{old.id}/duplicate")).json()["id"]
    copy = await db.get(Campaign, uuid.UUID(copy_id))
    await db.refresh(copy, attribute_names=["settings", "sources"])
    assert [(s.provider_key, s.manual_urls) for s in copy.sources] == [("manual", ["https://example.com"])]
    assert copy.settings["concurrency"] == 2


async def test_client_duplicate_without_connected_sources_keeps_nothing_of_theirs(client, db, owner, defaults,
                                                                                monkeypatch):
    """With no admin source connected, the old client pick (hunter) must not be reused: clear error instead."""
    _connected(monkeypatch, keys=())
    old = await _legacy_campaign(db, owner[1].id, owner[0].id, [("hunter", [])])
    r = await client.post(f"/api/v1/campaigns/{old.id}/duplicate")
    assert r.status_code == 503 and r.json()["error"]["code"] == "no_sources"


async def test_client_estimate_treats_a_demo_source_like_create(app, db, defaults, monkeypatch):
    """Create makes a demo (free) campaign from a demo source; the estimate must not quote real credits for it."""
    _connected(monkeypatch)
    user, _ = await make_user(db, billing_exempt=False)
    c = await login(app, user.email)
    e = (await c.post("/api/v1/campaigns/estimate",
                      json={**CAMPAIGN, "sources": [{"provider_key": "demo"}]})).json()
    assert e["credits_max"] == 0
    await c.aclose()


async def test_admin_edits_research_defaults(app, db, platform_admin, defaults, monkeypatch):
    """The admin's edit is saved, rejects fixtures, is admin-only, and is what the next client campaign runs on."""
    _connected(monkeypatch)
    user, _ = await make_user(db)
    customer = await login(app, user.email)
    c = await login(app, platform_admin[0].email)
    s = (await c.get("/api/v1/admin/settings")).json()
    assert s["research_defaults"]["concurrency"] == 2
    s["research_defaults"] = {**s["research_defaults"], "sources": ["osm"], "concurrency": 4,
                              "max_runtime_minutes": None}
    r = await c.put("/api/v1/admin/settings", json=s)
    assert r.status_code == 200 and r.json()["research_defaults"]["sources"] == ["osm"]
    assert (await c.get("/api/v1/admin/settings")).json()["research_defaults"]["concurrency"] == 4
    # A customer's campaign now runs on exactly the edited values.
    cid = (await customer.post("/api/v1/campaigns", json={**CAMPAIGN, "settings": CLIENT_OVERRIDES})).json()["id"]
    campaign = await db.get(Campaign, uuid.UUID(cid))
    await db.refresh(campaign, attribute_names=["settings", "sources"])
    assert [x.provider_key for x in campaign.sources] == ["osm"] and campaign.settings["concurrency"] == 4
    # Only platform admins may change them.
    assert (await customer.put("/api/v1/admin/settings", json=s)).status_code == 403
    s["research_defaults"]["sources"] = ["demo"]  # fixtures are not a search source
    assert (await c.put("/api/v1/admin/settings", json=s)).status_code == 422
    await c.aclose()
    await customer.aclose()


# ---------------------------------------------------------------- PayPal


@pytest.fixture
async def usd_package(db):
    pkg = CreditPackage(name_ar="باقة", name_en="Pack", credits=500, price=Decimal("50.00"), currency="USD")
    db.add(pkg)
    await db.commit()
    yield pkg
    await db.delete(pkg)
    await db.commit()


@pytest.fixture
def fake_paypal(monkeypatch):
    calls = {"orders": [], "captures": []}

    async def creds(db):
        return {"client_id": "cid-1234567890", "client_secret": "sec-1234567890", "mode": "sandbox"}

    async def create_order(c, *, amount, currency, reference, description, locale):
        calls["orders"].append((amount, currency, reference))
        return f"ORD-{uuid.uuid4().hex[:12]}", "https://www.sandbox.paypal.com/checkoutnow?token=x"

    def order(order_id, value="50.00", currency="USD"):
        return {"id": order_id, "purchase_units": [{"payments": {"captures": [
            {"id": f"CAP-{order_id}", "status": "COMPLETED", "amount": {"currency_code": currency, "value": value}}]}}]}

    async def capture_order(c, order_id):
        calls["captures"].append(order_id)
        return calls.get("next_order") or order(order_id)

    monkeypatch.setattr(paypal, "credentials", creds)
    monkeypatch.setattr(paypal, "create_order", create_order)
    monkeypatch.setattr(paypal, "capture_order", capture_order)
    calls["order"] = order
    return calls


@pytest.fixture
async def buyer(app, db):
    user, ws = await make_user(db, billing_exempt=False)
    c = await login(app, user.email)
    yield c, ws
    await c.aclose()


async def test_paypal_purchase_adds_credits_once(buyer, db, usd_package, fake_paypal):
    c, ws = buyer
    assert (await c.get("/api/v1/billing/summary")).json()["paypal_enabled"] is True
    r = await c.post("/api/v1/billing/paypal/orders", json={"package_id": str(usd_package.id)})
    assert r.status_code == 201
    oid = r.json()["order_id"]
    assert fake_paypal["orders"][0][:2] == (Decimal("50.00"), "USD")
    # Return page and a repeat (refresh / webhook race) grant the credits exactly once.
    first = await c.post("/api/v1/billing/paypal/capture", json={"order_id": oid})
    again = await c.post("/api/v1/billing/paypal/capture", json={"order_id": oid})
    assert first.status_code == again.status_code == 200 and first.json()["status"] == "approved"
    assert fake_paypal["captures"] == [oid]
    w = await db.get(Workspace, ws.id)
    await db.refresh(w)
    assert w.credit_balance == 500
    assert not await credit_svc.on_trial(db, w)  # a purchase ends the trial
    # An unfinished checkout is not a request awaiting the admin's review.
    assert (await c.get("/api/v1/billing/summary")).json()["pending_topups"] == 0


async def test_paypal_amount_mismatch_grants_nothing(buyer, db, usd_package, fake_paypal):
    c, ws = buyer
    oid = (await c.post("/api/v1/billing/paypal/orders", json={"package_id": str(usd_package.id)})).json()["order_id"]
    fake_paypal["next_order"] = fake_paypal["order"](oid, value="5.00")
    r = await c.post("/api/v1/billing/paypal/capture", json={"order_id": oid})
    assert r.status_code == 502 and r.json()["error"]["code"] == "paypal_amount_mismatch"
    w = await db.get(Workspace, ws.id)
    await db.refresh(w)
    assert w.credit_balance == 0


async def test_cancelled_checkout_is_not_reviewable(app, buyer, db, usd_package, fake_paypal, platform_admin):
    c, ws = buyer
    oid = (await c.post("/api/v1/billing/paypal/orders", json={"package_id": str(usd_package.id)})).json()["order_id"]
    topup = await db.scalar(select(TopUpRequest).where(TopUpRequest.provider_order_id == oid))
    admin = await login(app, platform_admin[0].email)
    r = await admin.post(f"/api/v1/admin/topups/{topup.id}/approve")
    assert r.status_code == 409 and r.json()["error"]["code"] == "paypal_auto"  # never approved by hand
    await admin.aclose()
    r = await c.post("/api/v1/billing/paypal/cancel", json={"order_id": oid})
    assert r.json()["status"] == "rejected"


async def test_checkout_unavailable_until_paypal_is_connected(buyer, usd_package):
    c, _ = buyer
    assert (await c.get("/api/v1/billing/summary")).json()["paypal_enabled"] is False
    r = await c.post("/api/v1/billing/paypal/orders", json={"package_id": str(usd_package.id)})
    assert r.status_code == 503 and r.json()["error"]["code"] == "payments_unavailable"


async def test_declined_payment_is_told_once_and_outages_are_not(buyer, db, usd_package, fake_paypal, monkeypatch):
    from app.models import Notification

    c, ws = buyer

    async def failed_notes():
        rows = await db.scalars(
            select(Notification).where(Notification.workspace_id == ws.id, Notification.kind == "payment_failed")
        )
        return rows.all()

    oid = (await c.post("/api/v1/billing/paypal/orders", json={"package_id": str(usd_package.id)})).json()["order_id"]
    fake_paypal["next_order"] = {"id": oid, "purchase_units": [{"payments": {"captures": []}}]}
    for _ in range(2):  # the return page retries: still one notification
        r = await c.post("/api/v1/billing/paypal/capture", json={"order_id": oid})
        assert r.json()["error"]["code"] == "paypal_not_completed"
    [note] = await failed_notes()
    assert note.params["order_id"] == oid

    async def unreachable(creds, order_id):
        raise paypal.PayPalError("Could not reach PayPal; please try again")

    monkeypatch.setattr(paypal, "capture_order", unreachable)
    other = (await c.post("/api/v1/billing/paypal/orders", json={"package_id": str(usd_package.id)})).json()["order_id"]
    assert (await c.post("/api/v1/billing/paypal/capture", json={"order_id": other})).status_code == 502
    assert len(await failed_notes()) == 1  # it may still complete through the webhook


# The webhook: the backup for a client who paid but never came back to the dashboard.


@pytest.fixture
async def paypal_event(app, fake_paypal, monkeypatch):
    """Post an event as PayPal would; its signature check answers `ok`."""
    async def verify(creds, headers, event):
        return headers.get("paypal-transmission-sig") == "good"

    monkeypatch.setattr(paypal, "verify_webhook", verify)

    async def send(kind, resource=None, sig="good", **kw):
        body = kw or {"json": {"event_type": kind, "resource": resource}}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            return await c.post("/api/v1/payments/paypal/webhook", headers={"paypal-transmission-sig": sig}, **body)

    return send


def _captured(oid: str) -> dict:
    return {"supplementary_data": {"related_ids": {"order_id": oid}}}


async def _balance(db, ws) -> int:
    w = await db.get(Workspace, ws.id)
    await db.refresh(w)
    return w.credit_balance


async def test_webhook_grants_an_unreturned_payment_once(buyer, db, usd_package, fake_paypal, paypal_event):
    c, ws = buyer
    oid = (await c.post("/api/v1/billing/paypal/orders", json={"package_id": str(usd_package.id)})).json()["order_id"]
    assert (await paypal_event("CHECKOUT.ORDER.APPROVED", {"id": oid}, sig="forged")).status_code == 400
    assert await _balance(db, ws) == 0
    for _ in range(2):  # PayPal repeats events
        assert (await paypal_event("CHECKOUT.ORDER.APPROVED", {"id": oid})).status_code == 200
        assert (await paypal_event("PAYMENT.CAPTURE.COMPLETED", _captured(oid))).status_code == 200
    assert (await c.post("/api/v1/billing/paypal/capture", json={"order_id": oid})).status_code == 200
    assert await _balance(db, ws) == 500


async def test_a_payment_taken_after_the_checkout_was_closed_still_adds_its_credits(
    buyer, db, usd_package, fake_paypal, paypal_event
):
    """The capture reached PayPal but its answer was lost, then the checkout was cancelled here: money was taken."""
    c, ws = buyer
    oid = (await c.post("/api/v1/billing/paypal/orders", json={"package_id": str(usd_package.id)})).json()["order_id"]
    assert (await c.post("/api/v1/billing/paypal/cancel", json={"order_id": oid})).json()["status"] == "rejected"
    # An approval alone takes no money: a cancelled checkout is not captured because of it.
    assert (await paypal_event("CHECKOUT.ORDER.APPROVED", {"id": oid})).status_code == 200
    assert fake_paypal["captures"] == [] and await _balance(db, ws) == 0
    assert (await paypal_event("PAYMENT.CAPTURE.COMPLETED", _captured(oid))).status_code == 200
    assert await _balance(db, ws) == 500


@pytest.mark.parametrize("body", [b"", b"not json", b"[]", b'"x"'])
async def test_a_malformed_webhook_is_refused_not_a_server_error(paypal_event, body):
    assert (await paypal_event("", content=body)).status_code == 400
