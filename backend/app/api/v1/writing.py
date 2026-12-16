"""How the workspace writes its outreach: style (instructions, signature, sample emails, learned examples), templates,
and a preview on one real lead."""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DB, CurrentPrincipal, audit, require_role
from app.core.errors import Conflict, NotFound
from app.models import OutreachTemplate
from app.models.enums import Role
from app.models.outreach import MAX_SAMPLES
from app.schemas.common import Message
from app.services import pitch as svc
from app.services.leads import get_business
from app.services.suppression import business_is_suppressed, suppression_sets

router = APIRouter(prefix="/outreach", tags=["outreach"])
MAX_TEMPLATES = 20


class Sample(BaseModel):
    subject: str = Field(default="", max_length=300)
    body: str = Field(min_length=1, max_length=5000)


class Example(BaseModel):
    subject: str = ""
    body: str
    business: str = ""
    at: str | None = None


class StyleIn(BaseModel):
    instructions: str = Field(default="", max_length=2000)
    signature: str = Field(default="", max_length=500)
    samples: list[Sample] = Field(default_factory=list, max_length=MAX_SAMPLES)
    tone: Literal["professional", "friendly", "concise", "consultative"] = "professional"
    length: Literal["short", "medium", "long"] = "short"
    default_template_id: uuid.UUID | None = None


class StyleOut(BaseModel):
    instructions: str
    signature: str
    samples: list[Sample]
    examples: list[Example]
    tone: str
    length: str
    default_template_id: uuid.UUID | None
    configured: bool  # anything set: the checklist's "writing style" step


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    mode: Literal["fixed", "guided"] = "guided"
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=10_000)


class TemplateOut(TemplateIn):
    id: uuid.UUID
    created_at: datetime


class PreviewIn(BaseModel):
    lead_id: uuid.UUID
    template_id: uuid.UUID | None = None


class PreviewOut(BaseModel):
    email_subject: str
    email_body: str
    provider: str


def _style_out(s) -> StyleOut:  # noqa: ANN001
    configured = bool(s.instructions.strip() or s.signature.strip() or s.samples or s.examples or s.default_template_id)
    return StyleOut(
        instructions=s.instructions, signature=s.signature, samples=[Sample(**x) for x in s.samples or []],
        examples=[Example(**x) for x in s.examples or []], tone=s.tone, length=s.length,
        default_template_id=s.default_template_id, configured=configured,
    )


@router.get("/style", response_model=StyleOut)
async def get_style(p: CurrentPrincipal, db: DB) -> StyleOut:
    style = await svc.get_style(db, p.workspace_id)
    await db.commit()
    return _style_out(style)


@router.put("/style", response_model=StyleOut, dependencies=[require_role(Role.ADMIN)])
async def put_style(body: StyleIn, p: CurrentPrincipal, db: DB) -> StyleOut:
    if body.default_template_id and await svc.get_template(db, p.workspace_id, body.default_template_id) is None:
        raise NotFound("Template not found")
    style = await svc.get_style(db, p.workspace_id)
    style.instructions, style.signature = body.instructions.strip(), body.signature.strip()
    style.samples = [s.model_dump() for s in body.samples if s.body.strip()]
    style.tone, style.length, style.default_template_id = body.tone, body.length, body.default_template_id
    await audit(db, p, "outreach.style_saved", "workspace", p.workspace_id)
    await db.commit()
    return _style_out(style)


@router.delete("/style/examples/{index}", response_model=StyleOut, dependencies=[require_role(Role.ADMIN)])
async def delete_example(index: int, p: CurrentPrincipal, db: DB) -> StyleOut:
    """Forget one email learned from the customer's edits."""
    style = await svc.get_style(db, p.workspace_id)
    examples = list(style.examples or [])
    if not 0 <= index < len(examples):
        raise NotFound("Example not found")
    examples.pop(index)
    style.examples = examples
    await db.commit()
    return _style_out(style)


@router.post("/style/preview", response_model=PreviewOut, dependencies=[require_role(Role.ANALYST)])
async def preview(body: PreviewIn, p: CurrentPrincipal, db: DB) -> PreviewOut:
    """Write an email for one real lead in the current style, without saving it."""
    b = await get_business(db, p.workspace_id, body.lead_id)
    if business_is_suppressed(b, await suppression_sets(db, p.workspace_id)):
        raise Conflict("This business is marked Do Not Contact", code="do_not_contact")
    draft = await svc.generate_draft(
        db, b, author_id=p.user.id, sender_fallback=p.user.full_name, template_id=body.template_id
    )
    out = PreviewOut(email_subject=draft.email_subject, email_body=draft.email_body, provider=draft.provider)
    await db.rollback()  # a preview is never kept
    return out


@router.get("/templates", response_model=list[TemplateOut])
async def list_templates(p: CurrentPrincipal, db: DB) -> list[TemplateOut]:
    rows = (
        await db.scalars(
            select(OutreachTemplate)
            .where(OutreachTemplate.workspace_id == p.workspace_id)
            .order_by(OutreachTemplate.created_at)
        )
    ).all()
    return [TemplateOut.model_validate(t, from_attributes=True) for t in rows]


@router.post("/templates", response_model=TemplateOut, status_code=201, dependencies=[require_role(Role.ADMIN)])
async def create_template(body: TemplateIn, p: CurrentPrincipal, db: DB) -> TemplateOut:
    count = len((await db.scalars(
        select(OutreachTemplate.id).where(OutreachTemplate.workspace_id == p.workspace_id)
    )).all())
    if count >= MAX_TEMPLATES:
        raise Conflict("You reached the maximum number of templates", code="too_many_templates")
    t = OutreachTemplate(workspace_id=p.workspace_id, **body.model_dump())
    db.add(t)
    await db.commit()
    await db.refresh(t)
    return TemplateOut.model_validate(t, from_attributes=True)


async def _template(db, workspace_id: uuid.UUID, template_id: uuid.UUID) -> OutreachTemplate:  # noqa: ANN001
    t = await svc.get_template(db, workspace_id, template_id)
    if t is None:
        raise NotFound("Template not found")
    return t


@router.put("/templates/{template_id}", response_model=TemplateOut, dependencies=[require_role(Role.ADMIN)])
async def update_template(template_id: uuid.UUID, body: TemplateIn, p: CurrentPrincipal, db: DB) -> TemplateOut:
    t = await _template(db, p.workspace_id, template_id)
    for k, v in body.model_dump().items():
        setattr(t, k, v)
    await db.commit()
    await db.refresh(t)
    return TemplateOut.model_validate(t, from_attributes=True)


@router.delete("/templates/{template_id}", response_model=Message, dependencies=[require_role(Role.ADMIN)])
async def delete_template(template_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Message:
    t = await _template(db, p.workspace_id, template_id)
    await db.delete(t)
    await db.commit()
    return Message(message="Template deleted")
