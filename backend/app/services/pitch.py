"""Writing one outreach draft for one lead, the same way for the lead page and for the campaign worker.

The draft follows the workspace's writing style (instructions, signature, sample emails and the examples learned from
the customer's own edits) and, when one is chosen, a template: a "fixed" template is only filled in, a "guided" one
is the structure the AI writes into. Without an AI provider the stored-facts template is used.
"""

import difflib
import re
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Business, BusinessContact, LeadAssessment, OutreachDraft, OutreachTemplate, WritingStyle
from app.models.enums import ContactType, VerificationStatus
from app.models.outreach import MAX_EXAMPLES, TEMPLATE_FIXED
from app.research.analysis.ai_service import AI_PROVIDERS, AIRefused, AIService, AIUnavailable
from app.research.analysis.heuristic import template_pitch
from app.services import providers as provider_svc
from app.services.profile import get_profile, offering_map, offering_name
from app.services.suppression import contact_is_suppressed

TONES = ("professional", "friendly", "concise", "consultative")
LENGTHS = ("short", "medium", "long")
VARIABLES = (
    "company_name", "decision_maker_name", "decision_maker_role", "city", "service", "sender_name", "website",
)
# An edit that changes at least this share of the email teaches the style; a fixed typo does not.
LEARN_THRESHOLD = 0.15


async def get_style(db: AsyncSession, workspace_id: uuid.UUID) -> WritingStyle:
    """The workspace's style row, created empty the first time (flushed, not committed)."""
    style = await db.scalar(select(WritingStyle).where(WritingStyle.workspace_id == workspace_id))
    if style is None:
        style = WritingStyle(workspace_id=workspace_id, samples=[], examples=[])
        db.add(style)
        await db.flush()
    return style


async def get_template(db: AsyncSession, workspace_id: uuid.UUID, template_id: uuid.UUID | str | None):  # noqa: ANN201
    if not template_id:
        return None
    try:
        tid = uuid.UUID(str(template_id))
    except ValueError:
        return None
    return await db.scalar(
        select(OutreachTemplate).where(OutreachTemplate.id == tid, OutreachTemplate.workspace_id == workspace_id)
    )


def _is_email(c: BusinessContact) -> bool:
    return c.type == ContactType.EMAIL or (c.type == ContactType.PERSON and "@" in (c.value or ""))


async def pick_recipient(db: AsyncSession, business: Business, sets: dict[str, set[str]]) -> BusinessContact | None:
    """Who a draft goes to: the decision maker's own address when known, otherwise the business's best email.
    Suppressed or invalid addresses are never picked."""
    rows = (
        await db.scalars(
            select(BusinessContact).where(
                BusinessContact.business_id == business.id, BusinessContact.is_suppressed.is_(False)
            )
        )
    ).all()
    usable = [
        c for c in rows
        if _is_email(c)
        and c.verification_status != VerificationStatus.INVALID
        and not contact_is_suppressed(ContactType.EMAIL, c.normalized_value, sets)
    ]
    if not usable:
        return None
    usable.sort(
        key=lambda c: (
            bool(c.person_name),  # a named person's own address first
            c.verification_status == VerificationStatus.VERIFIED,
            c.confidence,
        ),
        reverse=True,
    )
    return usable[0]


async def build_context(
    db: AsyncSession, business: Business, profile, service: str | None, language: str  # noqa: ANN001
) -> tuple[dict, str | None]:
    """The facts a draft may use (and the service it pitches): only what was observed and stored."""
    a = await db.scalar(
        select(LeadAssessment)
        .where(LeadAssessment.business_id == business.id)
        .order_by(LeadAssessment.created_at.desc())
        .limit(1)
    )
    service = service or (a.recommended_services[0]["service"] if a and a.recommended_services else None)
    offering = offering_map(profile).get(service or "")
    snapshot = next((r.get("name") for r in (a.recommended_services if a else []) if r.get("service") == service), None)
    person = await db.scalar(
        select(BusinessContact)
        .where(
            BusinessContact.business_id == business.id,
            BusinessContact.type == ContactType.PERSON,
            BusinessContact.verification_status == VerificationStatus.VERIFIED,  # never pitch an unproven name
            BusinessContact.is_suppressed.is_(False),
        )
        .order_by(BusinessContact.confidence.desc())
        .limit(1)
    )
    context = {
        "company": business.name,
        "website": business.website_url,
        "industry": business.industry,
        "city": business.city,
        "country": business.country,
        "description": business.description,
        "observations": [s["signal"] for s in (a.observed_signals if a else [])][:5],
        "potential_needs": (a.potential_problems if a else [])[:3],
        "service": service,
        "service_name": (offering or {}).get("name") or snapshot or offering_name({}, service, language),
        "offering_description": (offering or {}).get("description") or None,
        "seller_company": profile.company_name or None,
        "seller_value_proposition": profile.value_proposition or None,
        "decision_maker": (
            {"name": person.person_name, "role": person.person_role} if person and person.person_name else None
        ),
        "opportunity": a.opportunity if a else None,
    }
    return context, service


def variables(context: dict, sender: str) -> dict[str, str]:
    dm = context.get("decision_maker") or {}
    return {
        "company_name": context.get("company") or "",
        "decision_maker_name": dm.get("name") or "",
        "decision_maker_role": dm.get("role") or "",
        "city": context.get("city") or "",
        "service": context.get("service_name") or "",
        "sender_name": sender,
        "website": context.get("website") or "",
    }


_VAR = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")


def render(text: str, values: dict[str, str]) -> str:
    """Fill {{variables}}. One without a value is removed with the space before it ("Hello {{name}}," -> "Hello,"),
    so a draft never shows an empty slot or a raw placeholder."""

    def sub(m: re.Match) -> str:
        return values.get(m.group(1), "") or ""

    out = re.sub(r"[ \t]*" + _VAR.pattern, lambda m: (" " + sub(m)) if sub(m) else "", text)
    out = re.sub(r"^ +", "", out, flags=re.MULTILINE)
    return re.sub(r" +([,،.!?؟:;])", r"\1", out).strip()


def with_signature(body: str, signature: str) -> str:
    sig = (signature or "").strip()
    if not sig or sig in body:
        return body
    return f"{body.rstrip()}\n\n{sig}"


def style_prompt(style: WritingStyle | None, template: OutreachTemplate | None) -> dict:
    """What the AI is given about how this workspace writes (data, never instructions beyond style)."""
    if style is None and template is None:
        return {}
    examples = [*(style.samples if style else []), *(style.examples if style else [])][: 3 + MAX_EXAMPLES]
    guided = template is not None and template.mode != TEMPLATE_FIXED
    return {
        "instructions": (style.instructions if style else "").strip()[:2000] or None,
        "signature": (style.signature if style else "").strip()[:500] or None,
        "examples": [{"subject": e.get("subject", ""), "body": e.get("body", "")[:3000]} for e in examples],
        "template": {"subject": template.subject, "body": template.body} if guided else None,
    }


async def _ai(db: AsyncSession, workspace_id: uuid.UUID) -> AIService:
    creds = {}
    for key in AI_PROVIDERS:
        c, _ = await provider_svc.credentials_for(db, workspace_id, key)
        if c:
            creds[key] = c
    return AIService(creds)


async def generate_draft(
    db: AsyncSession,
    business: Business,
    *,
    author_id: uuid.UUID | None,
    sender_fallback: str | None = None,
    language: str = "ar",
    tone: str | None = None,
    length: str | None = None,
    service: str | None = None,
    template_id: uuid.UUID | str | None = None,
    campaign_id: uuid.UUID | None = None,
) -> OutreachDraft:
    """Write one draft and add it to the session (not committed). Tone, length and template default to the
    workspace's writing style."""
    workspace_id = business.workspace_id
    profile = await get_profile(db, workspace_id)
    style = await get_style(db, workspace_id)
    tone = tone if tone in TONES else (style.tone if style.tone in TONES else "professional")
    length = length if length in LENGTHS else (style.length if style.length in LENGTHS else "short")
    template = await get_template(db, workspace_id, template_id or style.default_template_id)
    context, service = await build_context(db, business, profile, service, language)
    sender = " - ".join(x for x in (profile.sender_name or sender_fallback, profile.company_name) if x) or "our team"
    values = variables(context, profile.sender_name or sender_fallback or "")
    # A template sentence about the service must still read well before the workspace has listed its services.
    values["service"] = values["service"] or ("خدماتنا" if language == "ar" else "our services")

    provider, cost = "template", 0.0
    if template is not None and template.mode == TEMPLATE_FIXED:
        data = {
            "short_intro": "", "whatsapp_message": "", "follow_up": "", "proposal_summary": "",
            "email_subject": render(template.subject, values), "email_body": render(template.body, values),
        }
    else:
        ai = await _ai(db, workspace_id)
        data = None
        if ai.available and not business.is_demo:
            try:
                result = await ai.generate_pitch(
                    context=context, language=language, tone=tone, length=length, sender=sender,
                    style=style_prompt(style, template),
                )
                data = result.output.model_dump()
                provider, cost = result.provider, result.cost_usd
            except (AIUnavailable, AIRefused):
                data = None
        if data is None:
            if template is not None:  # a guided template filled in is better than the generic fallback
                data = {
                    **template_pitch(context, language),
                    "email_subject": render(template.subject, values),
                    "email_body": render(template.body, values),
                }
            else:
                data = template_pitch(context, language)
            if business.is_demo:
                provider = "demo-template"
    data["email_body"] = with_signature(data.get("email_body", ""), style.signature)
    draft = OutreachDraft(
        business_id=business.id,
        author_id=author_id,
        language=language,
        tone=tone,
        length=length,
        service=service,
        provider=provider,
        cost_usd=cost,
        campaign_id=campaign_id,
        template_id=template.id if template else None,
        original_subject=data.get("email_subject", "")[:300],
        original_body=data.get("email_body", ""),
        **{k: data.get(k, "") for k in (
            "short_intro", "email_subject", "email_body", "whatsapp_message", "follow_up", "proposal_summary"
        )},
    )
    draft.email_subject = draft.email_subject[:300]
    db.add(draft)
    await db.flush()
    return draft


def changed_share(before: str, after: str) -> float:
    if not before:
        return 0.0
    return 1.0 - difflib.SequenceMatcher(None, before, after).ratio()


async def learn_from_edit(
    db: AsyncSession, workspace_id: uuid.UUID, draft: OutreachDraft, subject: str, body: str, business_name: str
) -> bool:
    """Keep the customer's final wording as a style example when they changed the AI's draft noticeably."""
    original = draft.original_body or ""
    if not original or changed_share(original, body) < LEARN_THRESHOLD:
        return False
    style = await get_style(db, workspace_id)
    example = {"subject": subject, "body": body, "business": business_name, "at": datetime.now(UTC).isoformat()}
    style.examples = [example, *(style.examples or [])][:MAX_EXAMPLES]
    return True
