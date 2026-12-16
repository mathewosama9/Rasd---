"""Settings → Integrations: the workspace's webhook endpoints (owners and admins only), and the inbound route that
lets n8n / Zapier / Make / a CRM send a lead's status back (signed with the endpoint's secret, no session)."""

import hashlib
import json
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, ValidationError, model_validator
from sqlalchemy import func, select

from app.api.deps import DB, CurrentPrincipal, audit, require_role
from app.core.config import get_settings
from app.core.errors import AppError, NotFound
from app.core.ratelimit import enforce
from app.core.redis import async_redis
from app.models import Business, LeadNote, OutreachActivity, WebhookDelivery, WebhookEndpoint, Workspace
from app.models.enums import CrmStatus, Role
from app.research.enrichment.normalize import business_domain
from app.schemas.common import Message
from app.services import webhooks as svc
from app.services.leads import visible_business

router = APIRouter(prefix="/webhooks", tags=["webhooks"], dependencies=[require_role(Role.ADMIN)])
hooks_router = APIRouter(prefix="/hooks", tags=["webhooks"])

MAX_INBOUND_BYTES = 16 * 1024


class EndpointIn(BaseModel):
    url: str = Field(min_length=8, max_length=1000)
    events: list[str] = Field(min_length=1, max_length=len(svc.EVENTS))

    @model_validator(mode="after")
    def _known_events(self) -> "EndpointIn":
        unknown = [e for e in self.events if e not in svc.EVENTS]
        if unknown:
            raise ValueError(f"Unknown events: {', '.join(unknown)}")
        self.events = [e for e in svc.EVENTS if e in self.events]
        return self


class EndpointPatch(BaseModel):
    url: str | None = Field(default=None, min_length=8, max_length=1000)
    events: list[str] | None = Field(default=None, min_length=1, max_length=len(svc.EVENTS))
    active: bool | None = None

    @model_validator(mode="after")
    def _known_events(self) -> "EndpointPatch":
        if self.events is not None:
            if any(e not in svc.EVENTS for e in self.events):
                raise ValueError("Unknown event")
            self.events = [e for e in svc.EVENTS if e in self.events]
        return self


class EndpointOut(BaseModel):
    id: uuid.UUID
    url: str
    events: list[str]
    active: bool
    last_status: str | None
    last_error: str | None
    last_success_at: datetime | None
    disabled_at: datetime | None
    created_at: datetime
    inbound_url: str


class EndpointWithSecret(EndpointOut):
    secret: str  # returned only when created or regenerated


class DeliveryOut(BaseModel):
    id: uuid.UUID
    event: str
    status: str
    attempts: int
    response_code: int | None
    last_error: str | None
    next_attempt_at: datetime | None
    sent_at: datetime | None
    created_at: datetime


class EventsOut(BaseModel):
    events: list[str]


def _inbound_url(endpoint_id: uuid.UUID) -> str:
    return f"{get_settings().frontend_url.rstrip('/')}/api/v1/hooks/{endpoint_id}"


def _out(e: WebhookEndpoint, secret: str | None = None) -> EndpointOut:
    data = {
        "id": e.id,
        "url": e.url,
        "events": list(e.events or []),
        "active": e.active,
        "last_status": e.last_status,
        "last_error": e.last_error,
        "last_success_at": e.last_success_at,
        "disabled_at": e.disabled_at,
        "created_at": e.created_at,
        "inbound_url": _inbound_url(e.id),
    }
    return EndpointWithSecret(**data, secret=secret) if secret else EndpointOut(**data)


async def _endpoint(db: DB, workspace_id: uuid.UUID, endpoint_id: uuid.UUID) -> WebhookEndpoint:
    e = await db.get(WebhookEndpoint, endpoint_id)
    if e is None or e.workspace_id != workspace_id:
        raise NotFound("Endpoint not found")
    return e


@router.get("/events", response_model=EventsOut)
async def list_events() -> EventsOut:
    return EventsOut(events=list(svc.EVENTS))


@router.get("", response_model=list[EndpointOut])
async def list_endpoints(p: CurrentPrincipal, db: DB) -> list[EndpointOut]:
    rows = await db.scalars(
        select(WebhookEndpoint)
        .where(WebhookEndpoint.workspace_id == p.workspace_id)
        .order_by(WebhookEndpoint.created_at)
    )
    return [_out(e) for e in rows]


@router.post("", response_model=EndpointWithSecret, status_code=201)
async def create_endpoint(body: EndpointIn, p: CurrentPrincipal, db: DB) -> EndpointOut:
    count = await db.scalar(
        select(func.count()).select_from(WebhookEndpoint).where(WebhookEndpoint.workspace_id == p.workspace_id)
    )
    if (count or 0) >= svc.MAX_ENDPOINTS:
        raise AppError(f"Up to {svc.MAX_ENDPOINTS} endpoints per workspace", code="too_many_endpoints", status_code=409)
    url = await svc.check_url(body.url)
    e = WebhookEndpoint(workspace_id=p.workspace_id, url=url, events=body.events, active=True)
    secret = svc.set_secret(e)
    db.add(e)
    await db.flush()
    await audit(db, p, "webhook.created", "webhook_endpoint", e.id, {"host": svc.host_of(url), "events": body.events})
    await db.commit()
    await db.refresh(e)
    return _out(e, secret)


@router.patch("/{endpoint_id}", response_model=EndpointOut)
async def update_endpoint(
    endpoint_id: uuid.UUID, body: EndpointPatch, p: CurrentPrincipal, db: DB
) -> EndpointOut:
    e = await _endpoint(db, p.workspace_id, endpoint_id)
    if body.url is not None:
        e.url = await svc.check_url(body.url)
    if body.events is not None:
        e.events = body.events
    if body.active is not None and body.active != e.active:
        e.active = body.active
        if body.active:  # switched back on: a fresh start
            e.consecutive_failures = 0
            e.disabled_at = None
            e.last_status = None
            e.last_error = None
    await audit(db, p, "webhook.updated", "webhook_endpoint", e.id,
                {"fields": list(body.model_dump(exclude_unset=True))})
    await db.commit()
    await db.refresh(e)
    return _out(e)


@router.delete("/{endpoint_id}", response_model=Message)
async def delete_endpoint(endpoint_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Message:
    e = await _endpoint(db, p.workspace_id, endpoint_id)
    await db.delete(e)
    await audit(db, p, "webhook.deleted", "webhook_endpoint", endpoint_id, {"host": svc.host_of(e.url)})
    await db.commit()
    return Message(message="Endpoint deleted")


@router.post("/{endpoint_id}/secret", response_model=EndpointWithSecret)
async def regenerate_secret(endpoint_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> EndpointOut:
    """A new signing secret, shown this once; the old one stops working at once (both directions)."""
    e = await _endpoint(db, p.workspace_id, endpoint_id)
    secret = svc.set_secret(e)
    await audit(db, p, "webhook.secret_regenerated", "webhook_endpoint", e.id)
    await db.commit()
    await db.refresh(e)
    return _out(e, secret)


@router.post("/{endpoint_id}/test", response_model=DeliveryOut)
async def send_test(endpoint_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> DeliveryOut:
    e = await _endpoint(db, p.workspace_id, endpoint_id)
    await enforce(f"webhook:test:{e.id}", 10, 3600)
    delivery = await svc.send_test(db, e)
    await db.commit()
    await db.refresh(delivery)
    return DeliveryOut.model_validate(delivery, from_attributes=True)


@router.get("/{endpoint_id}/deliveries", response_model=list[DeliveryOut])
async def list_deliveries(
    endpoint_id: uuid.UUID, p: CurrentPrincipal, db: DB, limit: int = Query(20, ge=1, le=100)
) -> list[DeliveryOut]:
    e = await _endpoint(db, p.workspace_id, endpoint_id)
    rows = await db.scalars(
        select(WebhookDelivery)
        .where(WebhookDelivery.endpoint_id == e.id)
        .order_by(WebhookDelivery.created_at.desc())
        .limit(limit)
    )
    return [DeliveryOut.model_validate(d, from_attributes=True) for d in rows]


@router.post("/{endpoint_id}/deliveries/{delivery_id}/retry", response_model=DeliveryOut)
async def retry_delivery(endpoint_id: uuid.UUID, delivery_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> DeliveryOut:
    """Queue a failed delivery again (the worker sends it within a minute), with a fresh set of attempts."""
    e = await _endpoint(db, p.workspace_id, endpoint_id)
    d = await db.get(WebhookDelivery, delivery_id)
    if d is None or d.endpoint_id != e.id:
        raise NotFound("Delivery not found")
    if not e.active:
        raise AppError("Turn the endpoint on first", code="endpoint_inactive", status_code=409)
    if d.status != svc.FAILED or d.event == svc.TEST_EVENT:
        raise AppError("Only a failed event can be sent again", code="not_failed", status_code=409)
    d.status = svc.PENDING
    d.attempts = 0
    d.next_attempt_at = datetime.now(UTC)
    await audit(db, p, "webhook.retried", "webhook_delivery", d.id)
    await db.commit()
    await db.refresh(d)
    return DeliveryOut.model_validate(d, from_attributes=True)


# ---------------------------------------------------------------- inbound


class InboundIn(BaseModel):
    lead_id: uuid.UUID | None = None
    domain: str | None = Field(default=None, max_length=253)
    crm_status: CrmStatus | None = None
    note: str | None = Field(default=None, max_length=4000)
    follow_up_at: datetime | None = None

    @model_validator(mode="after")
    def _shape(self) -> "InboundIn":
        if not self.lead_id and not self.domain:
            raise ValueError("Send lead_id or domain")
        if self.crm_status is None and not (self.note or "").strip() and "follow_up_at" not in self.model_fields_set:
            raise ValueError("Nothing to update: send crm_status, note or follow_up_at")
        return self


def _inbound_error(message: str, code: str, status: int, details: dict | None = None) -> AppError:
    return AppError(message, code=code, status_code=status, details=details)


async def _first_use(endpoint_id: uuid.UUID, signature: str) -> None:
    """A signed request is accepted once: the same signature again (a replay inside the 5-minute window) is refused.
    The mark outlives the window, after which the timestamp check refuses it anyway. Fails closed without Redis."""
    key = f"hooks:seen:{endpoint_id}:{hashlib.sha256(signature.encode()).hexdigest()}"
    try:
        r = async_redis()
        try:
            fresh = await r.set(key, "1", nx=True, ex=svc.TOLERANCE_SECONDS * 2)
        finally:
            await r.aclose()
    except Exception as exc:  # noqa: BLE001
        raise AppError("Temporarily unavailable; try again shortly", status_code=503) from exc
    if not fresh:
        raise _inbound_error("This request was already received; sign each request when you send it", "replayed", 401)


@hooks_router.post("/{endpoint_id}", response_model=Message)
async def inbound(endpoint_id: uuid.UUID, request: Request, db: DB) -> Message:
    """An update for one lead, from the endpoint's own workflow. Signed exactly like our events:
    X-Rasd-Timestamp + X-Rasd-Signature = sha256=HMAC(secret, timestamp + "." + raw body)."""
    ip = request.client.host if request.client else "unknown"
    await enforce(f"hooks:ip:{ip}", 120, 60)
    await enforce(f"hooks:endpoint:{endpoint_id}", 60, 60)
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_INBOUND_BYTES:  # refused before a byte of it is read
        raise _inbound_error("Body too large", "too_large", 413)
    raw = await request.body()
    if len(raw) > MAX_INBOUND_BYTES:
        raise _inbound_error("Body too large", "too_large", 413)
    e = await db.get(WebhookEndpoint, endpoint_id)
    if e is None:
        raise _inbound_error("Unknown endpoint", "not_found", 404)
    signature = request.headers.get("x-rasd-signature")
    svc.verify(svc.secret_of(e), request.headers.get("x-rasd-timestamp"), raw, signature)
    await _first_use(e.id, signature or "")
    if not e.active:
        raise _inbound_error("This endpoint is turned off in Rasd", "endpoint_inactive", 403)
    ws = await db.get(Workspace, e.workspace_id)
    if ws is None or ws.suspended_at is not None or ws.deleted_at is not None:
        raise _inbound_error("This workspace is suspended", "workspace_suspended", 403)
    try:
        body = InboundIn.model_validate(json.loads(raw or b"{}"))
    except (ValueError, ValidationError) as exc:
        errors = exc.errors(include_url=False, include_context=False) if isinstance(exc, ValidationError) else None
        raise _inbound_error("Invalid body", "invalid_body", 422, {"errors": errors} if errors else None) from exc

    # Only leads the client holds: a business a campaign screened but did not deliver is not theirs to update.
    stmt = select(Business).where(
        Business.workspace_id == e.workspace_id, Business.deleted_at.is_(None), visible_business()
    )
    if body.lead_id:
        stmt = stmt.where(Business.id == body.lead_id)
    else:
        domain = business_domain(body.domain or "")
        if not domain:
            raise _inbound_error("Invalid domain", "invalid_body", 422)
        stmt = stmt.where(Business.normalized_domain == domain)
    b = await db.scalar(stmt.limit(1))
    if b is None:  # also what another workspace's lead looks like from here
        raise _inbound_error("Lead not found", "lead_not_found", 404)

    old = b.crm_status
    if body.crm_status is not None and body.crm_status != old:
        # The leads API rules: lifting do-not-contact needs an admin in the app, and marking it goes through the
        # app's suppression flow. An integration can do neither.
        if old == CrmStatus.DO_NOT_CONTACT or body.crm_status == CrmStatus.DO_NOT_CONTACT:
            raise _inbound_error("Do-not-contact can only be changed in Rasd", "do_not_contact_locked", 409)
        db.add(OutreachActivity(business_id=b.id, user_id=None, type="status_change",
                                payload={"from": old, "to": body.crm_status.value, "source": "webhook",
                                         "endpoint_id": str(e.id)}))
        b.crm_status = body.crm_status
    if "follow_up_at" in body.model_fields_set:
        at = body.follow_up_at
        b.follow_up_at = at.replace(tzinfo=UTC) if at and at.tzinfo is None else at
    note = (body.note or "").strip()
    if note:
        db.add(LeadNote(business_id=b.id, author_id=None, body=note))
    db.add(OutreachActivity(business_id=b.id, user_id=None, type="webhook_update",
                            payload={"source": "webhook", "endpoint_id": str(e.id),
                                     "crm_status": body.crm_status.value if body.crm_status else None,
                                     "note": note[:500] or None,
                                     "follow_up_at": b.follow_up_at.isoformat() if b.follow_up_at else None}))
    # The other integrations hear of it; the endpoint that sent it never does (no loops).
    await svc.status_changed(db, b, old, b.crm_status, "webhook", exclude_endpoint_id=e.id)
    await db.commit()
    return Message(message="Lead updated")
