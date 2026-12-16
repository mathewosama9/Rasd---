"""Customer webhooks: signed events out to the workspace's own endpoints (n8n, Zapier, Make, any CRM).

`emit()` writes one `WebhookDelivery` per active endpoint subscribed to the event, in the caller's transaction (an
event that rolls back sends nothing). The notify worker sends the rows (`deliver_due`, every 30 s) with backoff,
through the SSRF-hardened transport. Endpoints belong to one workspace: no platform or env URL ever gets an event.

Every request carries
    X-Rasd-Event: lead.qualified
    X-Rasd-Delivery: <delivery id>          (the same on every retry: receivers drop repeats with it)
    X-Rasd-Timestamp: <unix seconds>
    X-Rasd-Signature: sha256=<hex HMAC-SHA256(secret, timestamp + "." + body)>
and the body {"id", "event", "created_at", "data"}. Payloads never name a data source or provider, and carry no
costs. The shapes are documented in docs/integrations/n8n.md.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

import httpx
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import safe_http
from app.core.config import get_settings
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.errors import AppError
from app.models import Business, BusinessContact, Campaign, WebhookDelivery, WebhookEndpoint
from app.models.enums import ContactType, Role, VerificationStatus

log = logging.getLogger(__name__)

LEAD_QUALIFIED = "lead.qualified"
LEAD_STATUS_CHANGED = "lead.status_changed"
OUTREACH_SENT = "outreach.sent"
CAMPAIGN_FINISHED = "campaign.finished"
EVENTS = (LEAD_QUALIFIED, LEAD_STATUS_CHANGED, OUTREACH_SENT, CAMPAIGN_FINISHED)
TEST_EVENT = "webhook.test"

PENDING, SENT, FAILED = "pending", "sent", "failed"
MAX_ATTEMPTS = 6
BACKOFF_SECONDS = 30  # 30 s, 2 min, 8 min, 32 min, ~2 h between the six attempts
DISABLE_AFTER = 15  # failed attempts in a row (across deliveries) before the endpoint is switched off
TIMEOUT_SECONDS = 10.0
MAX_ENDPOINTS = 10
BATCH = 50
TOLERANCE_SECONDS = 300  # inbound: a signature older (or newer) than this is a replay
SECRET_PREFIX = "whsec_"  # noqa: S105 - a label, not a secret
# Only these campaign counters leave the platform: never providers, AI models, costs or failure details.
CAMPAIGN_STATS = ("target", "unique_leads", "qualified", "ready", "high_priority", "contacts_found", "verified_emails")
CONTACT_TYPES = (ContactType.EMAIL, ContactType.PHONE, ContactType.WHATSAPP, ContactType.SOCIAL)


class WebhookError(AppError):
    status_code = 422


# ---------------------------------------------------------------- secrets and signatures


def new_secret() -> str:
    return SECRET_PREFIX + secrets.token_urlsafe(32)


def set_secret(endpoint: WebhookEndpoint) -> str:
    """Give the endpoint a fresh secret; returns it in clear (shown to the customer this once)."""
    secret = new_secret()
    endpoint.encrypted_secret = encrypt_secret(secret)
    return secret


def secret_of(endpoint: WebhookEndpoint) -> str:
    return decrypt_secret(endpoint.encrypted_secret) or ""


def sign(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return "sha256=" + mac.hexdigest()


def verify(secret: str, timestamp: str | None, body: bytes, signature: str | None, now: float | None = None) -> None:
    """Raise unless `signature` is ours for this body and the timestamp is within five minutes."""
    if not secret or not timestamp or not signature:
        raise WebhookError("Missing signature headers", code="invalid_signature", status_code=401)
    try:
        ts = int(timestamp)
    except ValueError as exc:
        raise WebhookError("Invalid timestamp", code="invalid_signature", status_code=401) from exc
    if abs((now or time.time()) - ts) > TOLERANCE_SECONDS:
        raise WebhookError("Timestamp too old; sign each request when you send it", code="stale_timestamp",
                           status_code=401)
    try:
        given = signature.strip().encode("ascii")
    except UnicodeEncodeError:
        given = b""  # a header with non-ASCII characters is simply not our signature
    if not hmac.compare_digest(sign(secret, timestamp, body).encode(), given):
        raise WebhookError("Signature does not match", code="invalid_signature", status_code=401)


# ---------------------------------------------------------------- endpoint URLs


async def check_url(url: str) -> str:
    """A public http(s) URL or WebhookError: no internal hosts, private addresses, credentials or odd ports."""
    try:
        clean = safe_http.validate_url_shape(url)
        await safe_http.public_addresses(urlparse(clean).hostname or "")
    except safe_http.UnsafeURLError as exc:
        raise WebhookError("Use a public http(s) URL; internal and private addresses are not allowed",
                           code="unsafe_url") from exc
    return clean


def host_of(url: str) -> str:
    return urlparse(url).hostname or url


# ---------------------------------------------------------------- payloads


def lead_link(business_id: uuid.UUID) -> str:
    return f"{get_settings().frontend_url.rstrip('/')}/app/leads/{business_id}"


def _contact(c: BusinessContact) -> dict:
    out = {"type": c.type, "value": c.value, "verification_status": c.verification_status}
    if c.subtype and c.type == ContactType.SOCIAL:
        out["network"] = c.subtype
    return out


async def lead_payload(db: AsyncSession, business: Business) -> dict:
    """The fixed lead shape. Company contacts (not suppressed, not invalid) and the decision maker only when they
    were verified; a contact of an unverified person is left out entirely. No source, provider or cost."""
    contacts = list(
        await db.scalars(
            select(BusinessContact)
            .where(
                BusinessContact.business_id == business.id,
                BusinessContact.is_suppressed.is_(False),
                BusinessContact.verification_status != VerificationStatus.INVALID,
            )
            .order_by(BusinessContact.created_at)
        )
    )
    people = [
        c for c in contacts if c.type == ContactType.PERSON and c.verification_status == VerificationStatus.VERIFIED
    ]
    decision_maker = None
    if people:
        person = people[0]
        own = [c for c in contacts if c.person_name == person.person_name and c.type in CONTACT_TYPES]
        if "@" in person.value and not any(c.value == person.value for c in own):
            own.insert(0, BusinessContact(type=ContactType.EMAIL, value=person.value,
                                          verification_status=person.verification_status))
        decision_maker = {
            "name": person.person_name,
            "role": person.person_role,
            "contacts": [_contact(c) for c in own],
        }
    return {
        "id": str(business.id),
        "name": business.name,
        "website": business.website_url,
        "city": business.city,
        "country": business.country,
        "industry": business.industry,
        "contacts": [_contact(c) for c in contacts if c.type in CONTACT_TYPES and not c.person_name],
        "decision_maker": decision_maker,
        "score": business.latest_score,
        "priority": business.latest_priority,
        "crm_status": business.crm_status,
        "follow_up_at": business.follow_up_at.isoformat() if business.follow_up_at else None,
        "url": lead_link(business.id),
    }


def campaign_payload(campaign: Campaign) -> dict:
    stats = campaign.stats or {}
    return {
        "id": str(campaign.id),
        "name": campaign.name,
        "status": campaign.status,
        "is_demo": campaign.is_demo,
        "stats": {k: stats.get(k) for k in CAMPAIGN_STATS if k in stats},
        "url": f"{get_settings().frontend_url.rstrip('/')}/app/campaigns/{campaign.id}",
    }


SAMPLE_LEAD = {
    "id": "00000000-0000-0000-0000-000000000000",
    "name": "Sample Clinic",
    "website": "https://clinic.example",
    "city": "Riyadh",
    "country": "SA",
    "industry": "dental_clinics",
    "contacts": [{"type": "email", "value": "info@clinic.example", "verification_status": "verified"}],
    "decision_maker": None,
    "score": 82,
    "priority": "high",
    "crm_status": "new",
    "follow_up_at": None,
    "url": "https://rasdclients.com/app/leads/00000000-0000-0000-0000-000000000000",
}


# ---------------------------------------------------------------- emitting


async def subscribed(
    db: AsyncSession, workspace_id: uuid.UUID, event: str, exclude: uuid.UUID | None = None
) -> list[WebhookEndpoint]:
    rows = await db.scalars(
        select(WebhookEndpoint).where(WebhookEndpoint.workspace_id == workspace_id, WebhookEndpoint.active.is_(True))
    )
    return [e for e in rows if event in (e.events or []) and e.id != exclude]


async def emit(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    event: str,
    payload: dict | Callable[[], Awaitable[dict]],
    *,
    dedupe_key: str | None = None,
    exclude_endpoint_id: uuid.UUID | None = None,
) -> int:
    """Queue `event` for this workspace's subscribed endpoints; returns how many rows were written.

    `payload` may be an async factory, built only when someone is subscribed. With `dedupe_key`, an endpoint that
    already has a delivery with that key gets nothing new (lead.qualified goes out once per lead). The caller
    commits. `exclude_endpoint_id`: the endpoint an inbound update came from never hears its own change back.
    """
    if event not in EVENTS and event != TEST_EVENT:
        raise ValueError(event)
    endpoints = await subscribed(db, workspace_id, event, exclude_endpoint_id)
    if not endpoints:
        return 0
    if dedupe_key:
        done = set(
            await db.scalars(
                select(WebhookDelivery.endpoint_id).where(
                    WebhookDelivery.endpoint_id.in_([e.id for e in endpoints]),
                    WebhookDelivery.dedupe_key == dedupe_key,
                )
            )
        )
        endpoints = [e for e in endpoints if e.id not in done]
        if not endpoints:
            return 0
    data = payload if isinstance(payload, dict) else await payload()
    await db.flush()
    # ON CONFLICT: a concurrent emit with the same key (two workers scoring the same lead) is dropped here instead of
    # failing the caller's transaction (the scoring commit) with a unique violation.
    stmt = (
        pg_insert(WebhookDelivery)
        .values([{"endpoint_id": e.id, "event": event, "payload": data, "dedupe_key": dedupe_key} for e in endpoints])
        .on_conflict_do_nothing(constraint="uq_webhook_deliveries_dedupe")
        .returning(WebhookDelivery.id)
    )
    return len(list(await db.scalars(stmt)))


async def emit_lead(
    db: AsyncSession,
    business: Business,
    event: str,
    extra: dict | None = None,
    *,
    dedupe_key: str | None = None,
    exclude_endpoint_id: uuid.UUID | None = None,
) -> int:
    """A lead event: {"lead": <lead shape>, **extra}. Demo leads are sample data and never leave the platform."""
    if business.is_demo:
        return 0

    async def build() -> dict:
        return {"lead": await lead_payload(db, business), **(extra or {})}

    return await emit(db, business.workspace_id, event, build, dedupe_key=dedupe_key,
                      exclude_endpoint_id=exclude_endpoint_id)


async def lead_qualified(db: AsyncSession, business: Business) -> int:
    return await emit_lead(db, business, LEAD_QUALIFIED, dedupe_key=f"{LEAD_QUALIFIED}:{business.id}")


async def status_changed(
    db: AsyncSession, business: Business, old: str, new: str, via: str,
    exclude_endpoint_id: uuid.UUID | None = None,
) -> int:
    """`via`: app | bulk | outreach | webhook (where the change was made)."""
    if old == new:
        return 0
    return await emit_lead(db, business, LEAD_STATUS_CHANGED, {"from": old, "to": new, "via": via},
                           exclude_endpoint_id=exclude_endpoint_id)


async def campaign_finished(db: AsyncSession, campaign: Campaign, run_id: uuid.UUID | None = None) -> int:
    """Once per run (a worker retry of the same run sends nothing new). Demo searches never leave the platform."""
    if campaign.is_demo:
        return 0
    key = f"{CAMPAIGN_FINISHED}:{run_id}" if run_id else None
    return await emit(db, campaign.workspace_id, CAMPAIGN_FINISHED, {"campaign": campaign_payload(campaign)},
                      dedupe_key=key)


# ---------------------------------------------------------------- delivering


def body_of(delivery: WebhookDelivery) -> bytes:
    created = delivery.created_at or datetime.now(UTC)
    doc = {"id": str(delivery.id), "event": delivery.event, "created_at": created.isoformat(),
           "data": delivery.payload}
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"), default=str).encode()


def headers_for(delivery: WebhookDelivery, secret: str, body: bytes, timestamp: str | None = None) -> dict[str, str]:
    ts = timestamp or str(int(time.time()))
    return {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": "Rasd-Webhooks/1.0",
        "X-Rasd-Event": delivery.event,
        "X-Rasd-Delivery": str(delivery.id),
        "X-Rasd-Timestamp": ts,
        "X-Rasd-Signature": sign(secret, ts, body),
    }


def _transport() -> httpx.AsyncBaseTransport:
    """The connection dials only the public address it validated (tests replace this with a mock)."""
    return safe_http.pinned_transport()


async def post(url: str, body: bytes, headers: dict[str, str]) -> int:
    """POST once; returns the status code. One deadline covers DNS, connect, send and the reply's status line (httpx
    timeouts are per read, so a receiver dripping bytes could otherwise hold a worker for hours). The reply body is
    never read: closing the stream drops it."""
    async with asyncio.timeout(TIMEOUT_SECONDS):
        await check_url(url)
        async with httpx.AsyncClient(
            transport=_transport(), timeout=TIMEOUT_SECONDS, follow_redirects=False
        ) as client, client.stream("POST", url, content=body, headers=headers) as resp:
            return resp.status_code


def _error_text(exc: Exception) -> str:
    if isinstance(exc, WebhookError):
        return "blocked: not a public address"
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return "timeout"
    if isinstance(exc, httpx.HTTPError):
        return f"connection failed ({type(exc).__name__})"
    return f"error ({type(exc).__name__})"


async def _disable(db: AsyncSession, endpoint: WebhookEndpoint) -> None:
    """Switch the endpoint off; only the worker whose UPDATE flips it tells the customer (never twice)."""
    from app.services.notify.dispatcher import notify

    flipped = await db.scalar(
        update(WebhookEndpoint)
        .where(WebhookEndpoint.id == endpoint.id, WebhookEndpoint.active.is_(True))
        .values(active=False, disabled_at=datetime.now(UTC), last_status="disabled")
        .returning(WebhookEndpoint.id)
    )
    if flipped is None:
        return
    # SKIP LOCKED: a row another worker is sending right now stays with it (waiting on it here, while that worker
    # waits on this endpoint row, would deadlock); that worker marks it failed itself (see `attempt`).
    held = (
        select(WebhookDelivery.id)
        .where(WebhookDelivery.endpoint_id == endpoint.id, WebhookDelivery.status == PENDING)
        .with_for_update(skip_locked=True)
    )
    await db.execute(
        update(WebhookDelivery)
        .where(WebhookDelivery.id.in_(held.scalar_subquery()))
        .values(status=FAILED, last_error=DISABLED_ERROR)
    )
    await notify(db, "webhook_disabled", workspace_id=endpoint.workspace_id, min_role=Role.ADMIN,
                 params={"host": host_of(endpoint.url)}, link="/app/settings?tab=integrations")


DISABLED_ERROR = "endpoint disabled after repeated failures"
_ENDPOINT_STATE = ["active", "last_status", "last_error", "last_success_at", "consecutive_failures", "disabled_at"]


async def attempt(
    db: AsyncSession, delivery: WebhookDelivery, endpoint: WebhookEndpoint, *, retry: bool = True
) -> None:
    """One try; records the outcome on the delivery and the endpoint (the caller commits).

    Endpoint counters change through single UPDATEs (another worker may be sending to the same endpoint), and only
    while the endpoint is on, so a test event never relabels a switched-off endpoint.
    `retry=False` (the test event): a failure is final and does not count toward switching the endpoint off."""
    now = datetime.now(UTC)
    body = body_of(delivery)
    error: str | None = None
    code: int | None = None
    try:
        code = await post(endpoint.url, body, headers_for(delivery, secret_of(endpoint), body))
        if not 200 <= code < 300:
            error = f"HTTP {code}"
    except Exception as exc:  # noqa: BLE001 - every failure is recorded and retried, never raised to the worker
        error = _error_text(exc)
    delivery.attempts += 1
    delivery.response_code = code
    on = (WebhookEndpoint.id == endpoint.id, WebhookEndpoint.active.is_(True))
    if error is None:
        delivery.status = SENT
        delivery.sent_at = now
        delivery.last_error = None
        await db.execute(update(WebhookEndpoint).where(*on).values(
            last_status="ok", last_error=None, last_success_at=now, consecutive_failures=0))
        await db.refresh(endpoint, attribute_names=_ENDPOINT_STATE)
        return
    delivery.last_error = error[:500]
    if not retry:
        delivery.status = FAILED
        await db.execute(update(WebhookEndpoint).where(*on).values(last_error=error[:500]))
        await db.refresh(endpoint, attribute_names=_ENDPOINT_STATE)
        return
    if delivery.attempts >= MAX_ATTEMPTS:
        delivery.status = FAILED
    else:
        delivery.next_attempt_at = now + timedelta(seconds=BACKOFF_SECONDS * 4 ** (delivery.attempts - 1))
    failures = await db.scalar(
        update(WebhookEndpoint)
        .where(*on)
        .values(last_status="failing", last_error=error[:500],
                consecutive_failures=WebhookEndpoint.consecutive_failures + 1)
        .returning(WebhookEndpoint.consecutive_failures)
    )
    if failures is None:  # another worker switched the endpoint off while this one was sending
        delivery.status = FAILED
        delivery.last_error = DISABLED_ERROR
    elif failures >= DISABLE_AFTER:
        await _disable(db, endpoint)
    await db.refresh(endpoint, attribute_names=_ENDPOINT_STATE)


async def _claim(db: AsyncSession) -> tuple[WebhookDelivery, WebhookEndpoint] | None:
    """The next due delivery, row-locked until the caller commits; rows another worker holds are skipped."""
    row = (
        await db.execute(
            select(WebhookDelivery, WebhookEndpoint)
            .join(WebhookEndpoint, WebhookEndpoint.id == WebhookDelivery.endpoint_id)
            .where(
                WebhookDelivery.status == PENDING,
                WebhookDelivery.next_attempt_at <= datetime.now(UTC),
                WebhookEndpoint.active.is_(True),
            )
            .order_by(WebhookDelivery.next_attempt_at)
            .limit(1)
            .with_for_update(of=WebhookDelivery, skip_locked=True)
            .execution_options(populate_existing=True)
        )
    ).first()
    return (row[0], row[1]) if row else None


async def deliver_due(db: AsyncSession, limit: int = BATCH) -> dict[str, int]:
    """Send what is due now, one row at a time: each is claimed with SKIP LOCKED and committed with its outcome, so
    two workers never send the same row and a crash never re-sends what already went out. (Locking a whole batch
    would not do: the first commit releases the locks on the rest of it.)"""
    counts = {"sent": 0, "retry": 0, "failed": 0}
    for _ in range(limit):
        claimed = await _claim(db)
        if claimed is None:
            break
        delivery, endpoint = claimed
        await attempt(db, delivery, endpoint)
        await db.commit()
        counts[{SENT: "sent", FAILED: "failed"}.get(delivery.status, "retry")] += 1
    await db.commit()
    if any(counts.values()):
        log.info("webhook deliveries", extra=counts)
    return counts


async def send_test(db: AsyncSession, endpoint: WebhookEndpoint) -> WebhookDelivery:
    """A webhook.test delivery sent right away (one try, no retry), so the customer sees the result at once."""
    delivery = WebhookDelivery(endpoint_id=endpoint.id, event=TEST_EVENT, payload={"lead": SAMPLE_LEAD, "test": True})
    db.add(delivery)
    await db.flush()
    await db.refresh(delivery)
    await attempt(db, delivery, endpoint, retry=False)
    return delivery
