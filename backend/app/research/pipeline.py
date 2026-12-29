"""Deterministic, observable research pipeline.

DISCOVERY -> NORMALIZATION -> DEDUPLICATION -> COMPANY/CONTACT ENRICHMENT -> AI ANALYSIS -> LEAD SCORING
-> PERSIST -> NOTIFY

Properties:
- Each stage records events, counters and a checkpoint on `campaign_runs` so a run can resume after a
  pause or a worker restart without redoing finished work (per-lead flags make every step idempotent).
- Results are committed incrementally, so a provider failure never loses already-collected data.
- Pause/cancel/budget/runtime are checked between work units.
- A failed provider is isolated: other providers continue; the campaign ends PARTIALLY_COMPLETED.
- No mock data ever replaces a failed real call. Demo data only comes from the explicit demo provider.
"""

import asyncio
import logging
import random
import time
import uuid
from datetime import UTC, datetime
from statistics import median
from typing import Any

import httpx
from sqlalchemy import and_, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.redis import async_redis
from app.models import (
    Business,
    BusinessContact,
    BusinessEvidence,
    BusinessSource,
    Campaign,
    CampaignLead,
    CampaignRun,
    CampaignSource,
    LeadAssessment,
    LeadScore,
    ProviderUsage,
    Workspace,
    WorkspaceProfile,
)
from app.models.enums import CampaignStatus, ContactType, Priority, ProviderStatus, Stage, VerificationStatus
from app.research import delivery as dlv
from app.research import geo, serper
from app.research.analysis.ai_service import AI_PROVIDERS, AIRefused, AIService, AIUnavailable
from app.research.analysis.heuristic import heuristic_analysis
from app.research.analysis.schemas import BusinessAnalysis
from app.research.analysis.web_ai import COUNCIL, ask_council, dump_answers, load_answers, to_candidates
from app.research.catalog import INDUSTRY_RULES, decision_roles, industry_label, place_names
from app.research.enrichment import people_finders, truecaller
from app.research.enrichment.contacts import ContactFinding, classify_email, is_junk_email, social_profile_url
from app.research.enrichment.decision_makers import (
    DecisionMaker,
    attach_known_emails,
    extract_with_ai,
    from_text,
    merge,
    role_rank,
    search_linkedin,
    search_person_profiles,
)
from app.research.enrichment.dedupe import dedupe_candidates, find_existing_business
from app.research.enrichment.email_check import domain_accepts_mail
from app.research.enrichment.location import judge_location, place_names_for
from app.research.enrichment.normalize import (
    business_domain,
    homepage_url,
    normalize_email,
    normalize_name,
    normalize_phone,
)
from app.research.enrichment.relevance import (
    excluded_hit,
    is_closed,
    judge_industry,
    judge_site,
    listing_points,
    rule_verdict,
    target_brief,
)
from app.research.enrichment.social_profiles import SUPPORTED as SOCIAL_PLATFORMS
from app.research.enrichment.social_profiles import contacts_in_bio, fetch_profile, platform_of
from app.research.enrichment.social_search import (
    NAME_ONLY_NOTE,
    SEARCH_PLATFORMS,
    STRONG_CONFIDENCE,
    SearchBlocked,
    best_match,
    build_query,
    web_search,
)
from app.research.enrichment.verify_people import BusinessIdentity, Verdict, known_proofs, verify_people
from app.research.enrichment.website import WebsiteResearch, research_website
from app.research.providers.base import (
    BusinessCandidate,
    ProviderError,
    RateLimited,
    SearchQuery,
)
from app.research.providers.demo import DemoSiteTransport
from app.research.providers.hunter import HunterClient
from app.research.providers.registry import get_discovery_provider
from app.research.scoring.scorer import ContactSummary, ScoringInput, score_lead
from app.research.scraping.browser import BrowserSession, BrowserUnavailable, PageSource
from app.research.scraping.parsers import ScrapeBlocked
from app.research.scraping.sessions import SessionExpired, daily_limit, load_sessions, mark_expired, take_quota
from app.services import credits as credit_svc
from app.services import providers as provider_svc
from app.services import webhooks as webhook_svc
from app.services.events import emit, publish
from app.services.notify.events import campaign_first_ready
from app.services.profile import seller_context
from app.services.suppression import contact_is_suppressed, suppression_sets

log = logging.getLogger(__name__)
PERSON_NOTE = "Named individual: treat as personal data; confirm a lawful basis before contacting."
# Contact rows that belong to a named decision maker (their own email/phone/WhatsApp/profile, not the business's).
PERSON_CHANNEL = "decision_maker"

DEFAULT_SETTINGS: dict[str, Any] = {
    "target_count": 20,
    "max_companies": 40,
    "max_pages_per_site": 8,
    "enrichment": True,
    "ai_analysis": True,
    "email_verification": False,
    "min_score": 50,
    "max_budget_usd": 5.0,
    "max_runtime_minutes": None,  # None: run until done (the admin can set a cap in Admin → Settings)
    "concurrency": 4,
    "exclude_duplicates": False,
    # Delivery (research/delivery.py): reachable leads researched beyond the requested count, and businesses
    # screened per lead asked for.
    "companies_per_target": dlv.DEFAULT_COMPANIES_PER_TARGET,
    # Relevance gate (enrichment/relevance.py): drop closed places, places far from the city and other kinds of
    # business before anything is spent on them.
    "relevance_check": True,
}
# Lists the user supplied themselves: kept wherever the businesses are.
USER_SOURCES = {"manual", "import", "demo"}

MAX_PROVIDER_ATTEMPTS = 3
# Hygiene signals that say little about a service opportunity; excluded from evidence strength.
BASELINE_SIGNALS = {"https", "mobile_viewport", "english_content", "arabic_content"}
# Evidence captured outside the business website; kept when the website research is refreshed.
EXTERNAL_EVIDENCE_KINDS = ("listing", "social_profile")


def _evidence_rank(verdict: str | None, group: Any) -> tuple[int, int, int]:
    """Best proof first, so the campaign cap keeps confirmed businesses and not whichever source ran first."""
    has_contact = any(c.phone or c.email for c in group.all)
    return (2 if verdict == "match" else 0, len({c.source_provider for c in group.all}), int(has_contact))


def _identifiers(group: Any, phone: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in group.all:
        for k, v in item.identifiers.items():
            out.setdefault(k, v)
    if phone:
        out["phone"] = phone
    return out


def _sources_of(contact: BusinessContact) -> list[str]:
    return list((contact.evidence or {}).get("sources") or [contact.source_provider])


def _source_family(provider: str) -> str:
    """Values seen twice by one source family (the site's pages, or one engine's results) are not corroborated."""
    p = (provider or "").split("+")[0]
    if p in ("website", "structured_data", "manual", "imported"):
        return "website"
    if p in ("social_search", "social_profile", "person_search", "instagram", "facebook", "tiktok", "x", "snapchat"):
        return "social"
    return p


async def _cache_get(key: str) -> list | None:
    """Cached research-council answers, or None (missing, expired or no Redis)."""
    try:
        r = async_redis()
        try:
            raw = await r.get(key)
        finally:
            await r.aclose()
    except Exception:  # noqa: BLE001 - no cache: ask again
        return None
    return load_answers(raw) if raw else None


async def _cache_set(key: str, value: str, ttl: int) -> None:
    try:
        r = async_redis()
        try:
            await r.set(key, value, ex=ttl)
        finally:
            await r.aclose()
    except Exception:  # noqa: BLE001, S110 - caching is best effort
        pass


MIN_UNITS_FOR_PACE = 3  # finished work units before this run's own pace is trusted over recent runs
FIRST_READY_LEADS = 5  # "your first clients are ready" fires at this many...
FIRST_READY_MIN_LEFT = 3  # ...and only if enough are still running for the early notice to be useful


class StopRun(Exception):
    """Raised to stop the run cleanly (pause, cancel, budget or runtime cap)."""

    def __init__(self, reason: str, status: CampaignStatus, code: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status
        self.code = code  # stable key the UI translates (e.g. "max_budget")


def campaign_settings(campaign: Campaign) -> dict[str, Any]:
    return {**DEFAULT_SETTINGS, **(campaign.settings or {})}


class CampaignPipeline:
    def __init__(
        self,
        db: AsyncSession,
        campaign: Campaign,
        run: CampaignRun,
        *,
        site_transport: httpx.AsyncBaseTransport | None = None,
        page_source: PageSource | None = None,
        search_transport: httpx.AsyncBaseTransport | None = None,
        finder_transport: httpx.AsyncBaseTransport | None = None,
        council_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.db = db
        self.finder_transport = finder_transport  # paid people finders (Hunter/Apollo/Lusha); tests mock it
        self.page_source = page_source
        self.search_transport = search_transport
        self._social_blocked = False
        # Chromium busy (account out of threads): profile reads wait here and are retried after the batches.
        self._social_paused = False
        self._social_deferred: list[Business] = []
        self._search_blocked = False
        self._search_found = 0
        self._people_found = 0  # businesses whose decision maker was identified
        self._rate_start: tuple[float, int] | None = None  # (time, units done) when measurable work began
        self._typical_lead_seconds: float | None = None  # whole-run seconds per lead in recent runs
        self._people_search_blocked = False
        self._named_off_noted = False
        self._ai_for_people: AIService | None | bool = False  # False = not built yet
        self._brave_key: str | None | bool = False  # False = not looked up yet
        self._roles: tuple[str, ...] | None = None
        self._finders: list[tuple[str, Any]] | None = None  # connected paid people finders, in order
        self._finder_off: set[str] = set()  # finders that failed for an account reason during this run
        self._caller_id: truecaller.TruecallerCheck | None | bool = False  # False = not built yet
        self._person_search_blocked = False
        self._direct_found = 0  # decision makers delivered with a direct email/phone
        self._people_rejected = 0  # candidates turned down by verification (not delivered)
        self._out_of_place: dict[str, int] = {}  # leads removed by the location rule: outside / unknown
        self._wrong_kind = 0  # leads removed after enrichment: not proven to be what was asked for
        self._council: dict[str, str] | None = None  # connected research-council models -> key
        self._council_off: set[str] = set()
        self._council_blocked = False
        self.council_transport = council_transport  # tests mock the research-council APIs
        self._place: geo.Place | None = None  # where this campaign searches from (see geo.py)
        self.campaign = campaign
        self.run = run
        self.settings = campaign_settings(campaign)
        self.started = time.monotonic()
        self.site_transport = site_transport
        self.demo_profiles: dict[str, dict] = {}
        self.workspace: Workspace | None = None
        self.only_business: uuid.UUID | None = None  # re-analysis of a single lead
        self.partial_reasons: list[str] = list((run.checkpoint or {}).get("partial_reasons", []))
        self._last_progress_push = 0.0
        self._an_ctx: dict[str, Any] | None = None  # analysis context, built on first use

    # ---------------------------------------------------------------- helpers

    @property
    def checkpoint(self) -> dict:
        return dict(self.run.checkpoint or {})

    def _set_checkpoint(self, **updates: Any) -> None:
        cp = self.checkpoint
        cp.update(updates)
        cp["partial_reasons"] = sorted(set(self.partial_reasons))
        self.run.checkpoint = cp

    def _stage_done(self, stage: Stage) -> bool:
        return stage.value in self.checkpoint.get("completed_stages", [])

    async def _complete_stage(self, stage: Stage) -> None:
        done = set(self.checkpoint.get("completed_stages", []))
        done.add(stage.value)
        self._set_checkpoint(completed_stages=sorted(done))
        await self.db.commit()

    async def event(
        self,
        stage: Stage | str,
        event_type: str,
        message: str,
        *,
        t: str | None = None,
        p: dict[str, Any] | None = None,
        **kw: Any,
    ) -> None:
        """`message` is the English log line; `t`/`p` let the UI render it in the user's language."""
        if t:
            kw["data"] = {**(kw.get("data") or {}), "t": t, "p": p or {}}
        await emit(
            self.db,
            campaign_id=self.campaign.id,
            run_id=self.run.id,
            stage=str(stage),
            event_type=event_type,
            message=message,
            **kw,
        )

    async def _set_status(self, status: CampaignStatus, stage: Stage) -> None:
        self.campaign.status = status
        self.campaign.stage = stage.value
        self.run.status = status
        self.run.stage = stage.value
        await self.db.commit()
        await self.push_progress(force=True)

    async def check_control(self) -> None:
        """Honour pause/cancel requests and budget/runtime caps between work units."""
        status = await self.db.scalar(select(Campaign.status).where(Campaign.id == self.campaign.id))
        if status == CampaignStatus.CANCELLED:
            raise StopRun("Cancelled by user", CampaignStatus.CANCELLED, "cancelled")
        if status == CampaignStatus.PAUSED:
            raise StopRun("Paused by user", CampaignStatus.PAUSED, "paused")
        elapsed_min = (time.monotonic() - self.started) / 60 + float(self.checkpoint.get("elapsed_minutes", 0))
        cap = self.settings.get("max_runtime_minutes")
        if cap and elapsed_min > float(cap):
            raise StopRun("Maximum runtime reached", CampaignStatus.PARTIALLY_COMPLETED, "max_runtime")
        await self.check_budget()

    async def check_budget(self) -> None:
        await self._refresh_costs()
        if self.campaign.cost_discovery + self.campaign.cost_ai >= float(self.settings["max_budget_usd"]):
            raise StopRun("Maximum budget reached", CampaignStatus.PARTIALLY_COMPLETED, "max_budget")

    # ---------------------------------------------------------------- credits (see services/credits.py)

    async def _credits_per_contact(self) -> int:
        """0 when this run is not metered (demo campaign, exempt workspace or free contacts)."""
        if not hasattr(self, "_per_contact"):
            ws = self.workspace
            if self.campaign.is_demo or ws is None or ws.billing_exempt:
                self._per_contact = 0
            else:
                self._per_contact = max(0, (await credit_svc.platform_settings(self.db)).credits_per_contact)
        return self._per_contact

    async def _credit_room(self) -> int | None:
        """How many more new contacts the balance can pay for (None = unmetered). Stops the run at zero."""
        per = await self._credits_per_contact()
        if not per:
            return None
        balance = await self.db.scalar(select(Workspace.credit_balance).where(Workspace.id == self.workspace.id))
        room = int(balance or 0) // per
        if room <= 0:
            raise StopRun("Credits exhausted", CampaignStatus.PARTIALLY_COMPLETED, "credits_exhausted")
        return room

    async def _refresh_costs(self) -> None:
        await self.db.flush()
        usage = await self.db.scalar(
            select(func.coalesce(func.sum(ProviderUsage.cost_usd), 0.0)).where(
                ProviderUsage.campaign_id == self.campaign.id
            )
        )
        ai = await self.db.scalar(
            select(func.coalesce(func.sum(LeadAssessment.cost_usd), 0.0)).where(
                LeadAssessment.campaign_id == self.campaign.id
            )
        )
        self.campaign.cost_discovery = round(float(usage or 0.0), 4)
        self.campaign.cost_ai = round(float(ai or 0.0), 4)

    async def compute_stats(self) -> dict[str, Any]:
        """Counters the client sees cover delivered leads only, so they never exceed what was asked for, and grow
        as leads pass the quality bar during the run. The screening behind them (reserve, unreachable, still to
        research) is under "internal", which only platform admins receive (see client_stats)."""
        cid = self.campaign.id
        target = int(self.settings["target_count"])
        finished = self._stage_done(Stage.LEAD_SCORING)
        in_view = and_(CampaignLead.campaign_id == cid, CampaignLead.delivery == dlv.DELIVERED)
        leads = (
            await self.db.execute(
                select(
                    func.count(),
                    func.count().filter(CampaignLead.enriched),
                    func.count().filter(CampaignLead.analyzed),
                    func.count().filter(CampaignLead.scored),
                    func.count().filter(CampaignLead.qualified),
                    func.count().filter(CampaignLead.priority == Priority.HIGH),
                    func.count().filter(CampaignLead.processing_error.is_not(None)),
                ).where(in_view)
            )
        ).one()
        by_state = dict(
            (
                await self.db.execute(
                    select(CampaignLead.delivery, func.count())
                    .where(CampaignLead.campaign_id == cid)
                    .group_by(CampaignLead.delivery)
                )
            ).all()
        )
        contact_rows = (
            await self.db.execute(
                select(BusinessContact.type, BusinessContact.verification_status, func.count())
                .join(CampaignLead, CampaignLead.business_id == BusinessContact.business_id)
                .where(in_view)
                .group_by(BusinessContact.type, BusinessContact.verification_status)
            )
        ).all()
        with_contacts = await self.db.scalar(
            select(func.count(func.distinct(BusinessContact.business_id)))
            .join(CampaignLead, CampaignLead.business_id == BusinessContact.business_id)
            .where(
                in_view,
                BusinessContact.type.in_([ContactType.EMAIL, ContactType.PHONE, ContactType.WHATSAPP]),
            )
        )

        def cap(n: Any) -> int:
            return min(int(n or 0), target)

        emails = sum(n for t, _, n in contact_rows if t == ContactType.EMAIL)
        verified = sum(n for t, v, n in contact_rows if t == ContactType.EMAIL and v == VerificationStatus.VERIFIED)
        cp = self.checkpoint
        delivered = cap(leads[0])
        stats = {
            "target": target,
            "discovered": int(cp.get("discovered", 0)),
            "duplicates_removed": int(cp.get("duplicates_removed", 0)),
            "unique_leads": delivered,
            "enriched": cap(leads[1]),
            "analyzed": cap(leads[2]),
            "scored": cap(leads[3]),
            "qualified": cap(leads[4]),
            "ready": delivered,  # every delivered lead is usable: researched, reachable, charged
            "high_priority": cap(leads[5]),
            "lead_errors": cap(leads[6]),
            "recent_found": list(cp.get("recent_found", [])),
            "contacts_found": sum(n for _, _, n in contact_rows),
            "businesses_with_contacts": cap(with_contacts),
            "emails_found": emails,
            "verified_emails": verified,
            "rate_limit_warnings": int(cp.get("rate_limit_warnings", 0)),
            "provider_failures": int(cp.get("provider_failures", 0)),
            "ai_provider": cp.get("ai_provider"),
            "internal": {
                "screened": sum(int(n) for n in by_state.values()),
                "delivered": int(by_state.get(dlv.DELIVERED, 0)),
                "ready": int(by_state.get(dlv.READY, 0)),
                "pending": int(by_state.get(dlv.PENDING, 0)),
                "no_contact": int(by_state.get(dlv.NO_CONTACT, 0)),
            },
        }
        stats["progress"] = self._progress(target, by_state, finished)
        stats["eta_seconds"] = self._eta_seconds(stats)
        return stats

    def _progress(self, target: int, by_state: dict, finished: bool) -> dict:
        """Progress in units of the requested leads: delivered ones, or the share of the screening pool already
        researched when that is further along (leads below the quality bar are delivered only at the end).
        Expressed against the target so the pool's size is not revealed. `None` percent means indeterminate."""
        if not self._stage_done(Stage.DEDUPLICATION) or target <= 0:
            return {"percent": None, "completed_units": 0, "total_units": None}
        if finished:
            return {"percent": 100.0, "completed_units": target, "total_units": target}
        delivered = min(int(by_state.get(dlv.DELIVERED, 0)), target)
        pool = sum(int(n) for n in by_state.values())
        researched = pool - int(by_state.get(dlv.PENDING, 0))
        share = researched / pool if pool else 0.0
        done = min(target, max(delivered, int(target * share)))
        pct = min(99.0, round(100 * done / target, 1))
        return {"percent": pct, "completed_units": done, "total_units": target}

    def _eta_seconds(self, s: dict) -> int | None:
        """Rough time left: this run's measured pace, else recent runs' pace; `None` when neither is known yet.

        Enrichment is the slowest unit, so the measured pace overstates the time left early on. That is deliberate:
        finishing sooner than promised is fine, later is not.
        """
        total, done = s["progress"]["total_units"], s["progress"]["completed_units"]
        if total == 0:
            return None
        if total is not None:
            if self._rate_start is None:
                self._rate_start = (time.monotonic(), done)
            began, done_then = self._rate_start
            if done - done_then >= MIN_UNITS_FOR_PACE:
                return round((time.monotonic() - began) / (done - done_then) * (total - done))
        if self._typical_lead_seconds is None:
            return None
        remaining = 1 - done / total if total else 1
        return round(self._typical_lead_seconds * (s["unique_leads"] or s["target"]) * remaining)

    async def _load_typical_pace(self) -> None:
        """Median seconds per lead across recent real runs, so a new run can estimate before it has a pace."""
        if self.campaign.is_demo:
            return
        rows = (
            await self.db.execute(
                select(CampaignRun.started_at, CampaignRun.finished_at, CampaignRun.counters)
                .join(Campaign, Campaign.id == CampaignRun.campaign_id)
                .where(
                    Campaign.is_demo.is_(False),
                    CampaignRun.finished_at.is_not(None),
                    CampaignRun.status.in_([CampaignStatus.COMPLETED, CampaignStatus.PARTIALLY_COMPLETED]),
                )
                .order_by(CampaignRun.finished_at.desc())
                .limit(30)
            )
        ).all()
        paces = [
            (finished - started).total_seconds() / counters["unique_leads"]
            for started, finished, counters in rows
            if started and (counters or {}).get("unique_leads")
        ]
        if len(paces) >= 3:
            self._typical_lead_seconds = median(paces)

    async def push_progress(
        self,
        force: bool = False,
        activity: str | None = None,
        provider: str | None = None,
        activity_t: tuple[str, dict[str, Any]] | None = None,
    ) -> None:
        now = time.monotonic()
        if not force and now - self._last_progress_push < 1.0:
            return
        self._last_progress_push = now
        await self._refresh_costs()
        stats = await self.compute_stats()
        self.campaign.stats = stats
        self.run.counters = stats
        await self.db.commit()
        await publish(
            self.campaign.id,
            {
                "type": "progress",
                "status": self.campaign.status,
                "stage": self.campaign.stage,
                "stats": stats,
                "activity": activity,
                "activity_t": {"t": activity_t[0], "p": activity_t[1]} if activity_t else None,
                "provider": provider,
                "cost": {"discovery": self.campaign.cost_discovery, "ai": self.campaign.cost_ai},
            },
        )
        if self.campaign.telegram_chat_id:
            from app.services.notifications import telegram_progress

            try:
                await telegram_progress(self.db, self.campaign, force=False)
            except Exception:  # noqa: BLE001 - chat updates are best-effort
                log.warning("telegram progress update failed", exc_info=True)

    # ---------------------------------------------------------------- main

    async def execute(self) -> CampaignStatus:
        self.workspace = await self.db.get(Workspace, self.campaign.workspace_id)
        if self.run.started_at is None:
            self.run.started_at = datetime.now(UTC)
        if self.campaign.started_at is None:
            self.campaign.started_at = datetime.now(UTC)
        self.campaign.last_error = None
        await self.db.commit()
        await self._load_typical_pace()
        await self.event(
            Stage.CREATED,
            "run_started",
            f"Run #{self.run.run_number} started" + (" (resumed)" if self.checkpoint else ""),
            t="run_resumed" if self.checkpoint else "run_started",
            p={"run": self.run.run_number},
        )
        final: CampaignStatus
        try:
            await self.check_control()
            await self._discover_and_research()
            if await self._should_expand():
                await self._expand()
                await self._discover_and_research()
            if self.settings["ai_analysis"] and not self._stage_done(Stage.AI_ANALYSIS):
                await self._set_status(CampaignStatus.ANALYZING, Stage.AI_ANALYSIS)
                await self.stage_analysis()
            if not self._stage_done(Stage.LEAD_SCORING):
                await self._set_status(CampaignStatus.ANALYZING, Stage.LEAD_SCORING)
                await self.stage_scoring()
            await self._complete_stage(Stage.PERSIST)
            final = CampaignStatus.PARTIALLY_COMPLETED if self.partial_reasons else CampaignStatus.COMPLETED
            stats = await self.compute_stats()
            if (
                stats["unique_leads"] == 0
                and self.checkpoint.get("provider_failures", 0)
                and not self.checkpoint.get("providers_succeeded")
            ):
                final = CampaignStatus.FAILED
                self.campaign.last_error = "All discovery providers failed."
        except StopRun as stop:
            final = stop.status
            if stop.status == CampaignStatus.PARTIALLY_COMPLETED:
                self.partial_reasons.append(stop.reason)
            await self.event(
                self.campaign.stage,
                "run_stopped",
                stop.reason,
                level="warning" if stop.status != CampaignStatus.PAUSED else "info",
                t=f"stop_{stop.code}" if stop.code else None,
            )
        except Exception as exc:
            log.exception("pipeline crashed")
            await self.db.rollback()
            # The rollback expired both rows; reading them below would raise, and the failure never be recorded.
            await self.db.refresh(self.campaign)
            await self.db.refresh(self.run)
            final = CampaignStatus.FAILED
            # Only the kind of error: its text can hold SQL with its values, and clients read this field and the
            # event below. The log above has the details.
            self.campaign.last_error = f"Internal error ({type(exc).__name__})"
            self.run.error = self.campaign.last_error
            await self.event(
                self.campaign.stage,
                "run_failed",
                f"Run failed: {self.campaign.last_error}",
                level="error",
                t="run_failed",
                p={"error": self.campaign.last_error},
            )

        elapsed = float(self.checkpoint.get("elapsed_minutes", 0)) + (time.monotonic() - self.started) / 60
        self._set_checkpoint(elapsed_minutes=round(elapsed, 3))
        if final == CampaignStatus.PAUSED:
            # The pause endpoint already set status; just persist the checkpoint.
            self.run.status = CampaignStatus.PAUSED
            await self.db.commit()
            await self.push_progress(force=True)
            return final
        if final == CampaignStatus.CANCELLED:
            self.run.status = CampaignStatus.CANCELLED
        else:
            self.campaign.status = final
            self.run.status = final
        self.campaign.stage = Stage.DONE.value
        self.run.stage = Stage.DONE.value
        now = datetime.now(UTC)
        self.run.finished_at = now
        self.campaign.completed_at = now
        if self.partial_reasons and final == CampaignStatus.PARTIALLY_COMPLETED:
            self.campaign.last_error = "; ".join(sorted(set(self.partial_reasons)))[:1000]
        await self.db.commit()
        await self.push_progress(force=True)
        await self.event(
            Stage.NOTIFY,
            "run_finished",
            f"Campaign finished with status {final.value}",
            data=self.campaign.stats,
            t="run_finished",
            p={"status": final.value},
        )
        await publish(self.campaign.id, {"type": "status", "status": final.value})
        return final

    async def _discover_and_research(self) -> None:
        if not self._stage_done(Stage.DISCOVERY):
            await self._set_status(CampaignStatus.DISCOVERING, Stage.DISCOVERY)
            candidates = await self.stage_discovery()
            await self.stage_persist_candidates(candidates)
            # Only now: a stop between searching and saving must search again, the results were only in memory.
            self._set_checkpoint(unsaved_sources=[])
            await self._complete_stage(Stage.DISCOVERY)
        if not self.settings["enrichment"]:
            await self._classify_listings()
        elif not self._stage_done(Stage.CONTACT_ENRICHMENT):
            await self._set_status(CampaignStatus.ENRICHING, Stage.COMPANY_ENRICHMENT)
            await self.stage_enrichment()

    async def _should_expand(self) -> bool:
        """A "get more" run whose pool ran dry before what is owed: search once more, wider. A first run does not:
        it already screened `max_companies`, so a second pass would mostly pay for the same listings again."""
        cp = self.checkpoint
        if not cp.get("more") or cp.get("expanded") or self.only_business is not None:
            return False
        if all(src.provider_key in USER_SOURCES for src in self.campaign.sources) and not self.campaign.is_demo:
            return False  # the client's own list: searching it again finds nothing new
        if await dlv.count_in(self.db, self.campaign.id, dlv.PENDING):
            return False
        owed = await self._outstanding()
        return owed > 0 and await dlv.count_in(self.db, self.campaign.id, dlv.READY) < owed

    async def _expand(self) -> None:
        """Run discovery again with room for what is still owed: providers are asked for more results than last
        time, and the ones already in this campaign are skipped when saved (stage_persist_candidates)."""
        owed = await self._outstanding() - await dlv.count_in(self.db, self.campaign.id, dlv.READY)
        screened = int(
            await self.db.scalar(select(func.count()).where(CampaignLead.campaign_id == self.campaign.id)) or 0
        )
        more = dlv.screening_size(owed, self.settings.get("companies_per_target"))
        self.settings["max_companies"] = min(screened + more, 1000)
        self.campaign.settings = {**(self.campaign.settings or {}), "max_companies": self.settings["max_companies"]}
        for src in self.campaign.sources:
            if src.status == "done":
                src.status = "pending"
        redo = {
            Stage.DISCOVERY.value,
            Stage.NORMALIZATION.value,
            Stage.DEDUPLICATION.value,
            Stage.COMPANY_ENRICHMENT.value,
            Stage.CONTACT_ENRICHMENT.value,
        }
        done = [x for x in self.checkpoint.get("completed_stages", []) if x not in redo]
        self._set_checkpoint(expanded=True, completed_stages=done)
        await self.db.commit()

    # ---------------------------------------------------------------- stages

    def _query(self, source: CampaignSource) -> SearchQuery:
        c = self.campaign
        return SearchQuery(
            country=c.country,
            city=c.city,
            region=c.region,
            language=c.language,
            industry=c.industry,
            keywords=list(c.keywords or []),
            excluded_keywords=list(c.excluded_keywords or []),
            company_size=c.company_size,
            limit=int(self.settings["max_companies"]),
            manual_urls=list(source.manual_urls or []),
        )

    async def stage_discovery(self) -> list[BusinessCandidate]:
        all_candidates: list[BusinessCandidate] = []
        sources = sorted(self.campaign.sources, key=lambda s: s.provider_key)
        if not sources:
            raise StopRun("No discovery sources selected", CampaignStatus.FAILED, "no_sources")
        await self._reopen_unsaved(sources)
        for source in sources:
            if source.status == "done":
                continue
            await self.check_control()
            key = source.provider_key
            try:
                provider = get_discovery_provider(key)
            except KeyError:
                source.status, source.last_error = "skipped", "Unknown provider"
                await self.event(
                    Stage.DISCOVERY,
                    "provider_skipped",
                    f"Unknown provider '{key}'",
                    level="warning",
                    provider_key=key,
                    t="unknown_provider",
                    p={"provider": key},
                )
                continue
            if self.campaign.is_demo != (key == "demo") and key not in ("manual",):
                source.status = "skipped"
                source.last_error = (
                    "Demo campaigns use only the demo provider"
                    if self.campaign.is_demo
                    else "The demo provider cannot be used in a real campaign"
                )
                await self.event(
                    Stage.DISCOVERY,
                    "provider_skipped",
                    source.last_error,
                    level="warning",
                    provider_key=key,
                    t="demo_only" if self.campaign.is_demo else "demo_not_allowed",
                )
                continue
            state = await provider_svc.provider_state(self.db, self.campaign.workspace_id, key)
            manual_ok = key in ("facebook", "manual") and source.manual_urls
            if state.status.value != "connected" and not manual_ok:
                source.status, source.last_error = "skipped", state.detail or state.status.value
                self.partial_reasons.append(f"{provider.info.name} unavailable ({state.status.value})")
                await self.event(
                    Stage.DISCOVERY,
                    "provider_unavailable",
                    f"{provider.info.name} skipped: {state.detail or state.status.value}",
                    level="warning",
                    provider_key=key,
                    t="provider_skipped",
                    p={"provider": key, "reason": state.status.value, "detail": state.detail},
                )
                await self.db.commit()
                continue
            source.status = "running"
            await self.db.commit()
            await self.event(
                Stage.DISCOVERY,
                "provider_started",
                f"Searching with {provider.info.name}",
                provider_key=key,
                t="provider_started",
                p={"provider": key},
            )
            await self.push_progress(
                force=True,
                activity=f"Searching {provider.info.name}",
                provider=key,
                activity_t=("searching", {"provider": key}),
            )
            ctx = await provider_svc.build_context(self.db, self.campaign.workspace_id, key, self.campaign.id)
            if self.campaign.is_demo:
                ctx.settings.update((self.campaign.research_spec or {}).get("demo_options", {}))
            try:
                query = self._query(source)
                found = await self._call_with_retries(key, lambda p=provider, q=query, c=ctx: p.search_businesses(q, c))
                source.status = "done"
                source.results_count = len(found)
                all_candidates.extend(found)
                self._set_checkpoint(
                    providers_succeeded=True,
                    discovered=int(self.checkpoint.get("discovered", 0)) + len(found),
                    unsaved_sources=[*self.checkpoint.get("unsaved_sources", []), key],
                    recent_found=(self.checkpoint.get("recent_found", []) + [c.name[:80] for c in found])[-12:],
                )
                if not self.campaign.is_demo:
                    await provider_svc.record_outcome(
                        self.db, self.campaign.workspace_id, key, ProviderStatus.CONNECTED
                    )
                await self.event(
                    Stage.DISCOVERY,
                    "provider_done",
                    f"{provider.info.name} returned {len(found)} businesses",
                    provider_key=key,
                    data={"count": len(found)},
                    t="provider_done",
                    p={"provider": key, "count": len(found)},
                )
                await self.push_progress(force=True)  # the customer's counter moves after every source
            except ProviderError as exc:
                source.status, source.last_error = "failed", str(exc)[:500]
                self._set_checkpoint(provider_failures=int(self.checkpoint.get("provider_failures", 0)) + 1)
                self.partial_reasons.append(f"{provider.info.name} failed")
                if not self.campaign.is_demo:
                    # 402/403 are account problems (no credits, tier lacks access) that do not fix themselves.
                    blocked = exc.status_code in (402, 403)
                    await provider_svc.record_outcome(
                        self.db,
                        self.campaign.workspace_id,
                        key,
                        ProviderStatus.REQUIRES_PERMISSION if blocked else ProviderStatus.ERROR,
                        str(exc),
                    )
                await self.event(
                    Stage.DISCOVERY,
                    "provider_failed",
                    f"{provider.info.name} failed: {exc}",
                    level="error",
                    provider_key=key,
                    t="provider_failed",
                    p={"provider": key, "error": str(exc)[:300]},
                )
            await self.db.commit()
        return all_candidates

    async def _reopen_unsaved(self, sources: list[CampaignSource]) -> None:
        """Sources that were searched before a pause, cancel or crash but whose results were not saved yet: search
        them again (and do not count them twice). Saving skips what already reached the campaign."""
        unsaved = set(self.checkpoint.get("unsaved_sources", []))
        if not unsaved:
            return
        lost = 0
        for source in sources:
            if source.provider_key in unsaved and source.status == "done":
                source.status = "pending"
                lost += source.results_count or 0
        self._set_checkpoint(
            unsaved_sources=[], discovered=max(0, int(self.checkpoint.get("discovered", 0)) - lost)
        )
        await self.db.commit()

    async def _call_with_retries(self, key: str, fn: Any) -> Any:
        for attempt in range(1, MAX_PROVIDER_ATTEMPTS + 1):
            try:
                return await fn()
            except RateLimited as exc:
                self._set_checkpoint(rate_limit_warnings=int(self.checkpoint.get("rate_limit_warnings", 0)) + 1)
                wait = min(exc.retry_after or 2**attempt, 30.0)
                await provider_svc.mark_rate_limited(self.campaign.workspace_id, key, wait)
                await self.event(
                    Stage.DISCOVERY,
                    "rate_limited",
                    f"{key} rate limited (attempt {attempt}/{MAX_PROVIDER_ATTEMPTS}); waiting {wait:.1f}s",
                    level="warning",
                    provider_key=key,
                    t="rate_limited",
                    p={"provider": key, "attempt": attempt, "max": MAX_PROVIDER_ATTEMPTS, "wait": round(wait, 1)},
                )
                if attempt == MAX_PROVIDER_ATTEMPTS:
                    raise
                await asyncio.sleep(wait)
            except ProviderError as exc:
                if not exc.retryable or attempt == MAX_PROVIDER_ATTEMPTS:
                    raise
                await asyncio.sleep(min(2**attempt + random.random(), 20))
            except httpx.HTTPError as exc:
                if attempt == MAX_PROVIDER_ATTEMPTS:
                    raise ProviderError(f"Network error: {exc}") from exc
                await asyncio.sleep(min(2**attempt + random.random(), 20))
        raise ProviderError("unreachable")

    async def stage_persist_candidates(self, candidates: list[BusinessCandidate]) -> None:
        await self._set_status(CampaignStatus.DISCOVERING, Stage.NORMALIZATION)
        groups, removed_in_batch = dedupe_candidates(candidates)
        groups = await self._relevance_gate(groups)
        await self._complete_stage(Stage.NORMALIZATION)
        await self._set_status(CampaignStatus.DISCOVERING, Stage.DEDUPLICATION)
        removed = removed_in_batch
        max_companies = int(self.settings["max_companies"])
        existing_count = await self.db.scalar(select(func.count()).where(CampaignLead.campaign_id == self.campaign.id))
        added = int(existing_count or 0)
        excluded_existing = 0
        ws = self.campaign.workspace_id
        undecided_ids: list[str] = list(self.checkpoint.get("undecided_businesses") or [])
        for group in groups:
            if added >= max_companies:
                break
            c = group.primary
            if c.is_demo != self.campaign.is_demo:
                continue
            business = None
            if group.keys:
                business = await find_existing_business(self.db, ws, group.keys, group.domain)
            # Known to the client only if a campaign delivered it; one that was only screened is still new to them.
            pre_existing = business is not None and bool(
                await self.db.scalar(
                    select(CampaignLead.id)
                    .where(CampaignLead.business_id == business.id, CampaignLead.delivery == dlv.DELIVERED)
                    .limit(1)
                )
            )
            if business is not None:
                already_linked = await self.db.scalar(
                    select(CampaignLead.id).where(
                        CampaignLead.campaign_id == self.campaign.id, CampaignLead.business_id == business.id
                    )
                )
                if already_linked:
                    removed += 1
                    continue
                if self.settings["exclude_duplicates"] and pre_existing:
                    excluded_existing += 1
                    removed += 1
                    continue
            if business is None:
                website = group.website_url
                business = Business(
                    workspace_id=ws,
                    name=c.name,
                    normalized_name=normalize_name(c.name) or c.name.lower(),
                    website_url=website,
                    normalized_domain=business_domain(website),
                    identifiers=_identifiers(group, group.phone),
                    industry=c.industry,
                    country=c.country,
                    city=c.city,
                    address=c.address,
                    description=c.description,
                    is_demo=c.is_demo,
                    language=self.campaign.language,
                )
                self.db.add(business)
                await self.db.flush()
            else:
                business.description = business.description or c.description
                if group.domain and not business.normalized_domain:  # found by phone; now we know its site
                    business.website_url, business.normalized_domain = group.website_url, group.domain
                merged = {**_identifiers(group, group.phone), **(business.identifiers or {})}
                if merged != (business.identifiers or {}):
                    business.identifiers = merged
            if not c.is_demo:
                await self._save_listing_contacts(business, group.all)
                await self._save_listing_evidence(business, group.all)
            for item in group.all:
                exists = await self.db.scalar(
                    select(BusinessSource.id).where(
                        BusinessSource.business_id == business.id,
                        BusinessSource.provider_key == item.source_provider,
                        BusinessSource.source_url == item.source_url,
                    )
                )
                if not exists:
                    self.db.add(
                        BusinessSource(
                            business_id=business.id,
                            campaign_id=self.campaign.id,
                            provider_key=item.source_provider,
                            source_url=item.source_url,
                            title=item.source_title,
                            snippet=item.description,
                            raw={k: v for k, v in item.raw.items() if k != "demo_profile"},
                            discovered_at=item.discovered_at,
                        )
                    )
            undecided = group.key in getattr(self, "_undecided_keys", set())
            if undecided:
                undecided_ids.append(str(business.id))
            self.db.add(
                CampaignLead(
                    campaign_id=self.campaign.id,
                    business_id=business.id,
                    run_id=self.run.id,
                    discovered_via=c.source_provider,
                    pre_existing=pre_existing,
                    promise=dlv.promise_score(group, undecided),
                )
            )
            if c.is_demo and "demo_profile" in c.raw:
                self._remember_demo(c.raw["demo_profile"])
            added += 1
            await self.db.commit()
        self._set_checkpoint(
            undecided_businesses=undecided_ids,
            duplicates_removed=int(self.checkpoint.get("duplicates_removed", 0)) + removed,
            demo_profiles=list(self.demo_profiles.values()) or self.checkpoint.get("demo_profiles", []),
        )
        await self.event(
            Stage.DEDUPLICATION,
            "dedup_done",
            f"{added} unique businesses saved; {removed} duplicates removed"
            + (f" ({excluded_existing} already known to this workspace were excluded)" if excluded_existing else ""),
            data={"unique": added, "duplicates_removed": removed},
            t="dedup_done_excluded" if excluded_existing else "dedup_done",
            p={"unique": added, "removed": removed, "excluded": excluded_existing},
        )
        await self._complete_stage(Stage.DEDUPLICATION)
        await self.push_progress(force=True)

    async def _relevance_gate(self, groups: list[Any]) -> list[Any]:
        """Keep only businesses the campaign asked for: open, in the city, and of the target kind (see
        enrichment/relevance.py). Nothing is dropped when the check cannot run (demo, no AI for the industry)."""
        if self.campaign.is_demo or not self.settings.get("relevance_check", True) or not groups:
            return groups
        if self._place is None:
            self._place = await geo.locate(self.campaign.country, self.campaign.city, self.campaign.region)
        dropped: dict[str, int] = {"closed": 0, "far": 0, "industry": 0}
        place_en, _ = place_names(self.campaign.country, self.campaign.city, self.campaign.region)
        kept = []
        for g in groups:
            if is_closed(g.all):
                dropped["closed"] += 1
            elif self._location_matters({c.source_provider for c in g.all}) and (
                self._judge_listing(g.all).status == "outside"
            ):
                dropped["far"] += 1  # unknown ones stay until their website is read
            else:
                kept.append(g)
        rule = INDUSTRY_RULES.get(self.campaign.industry or "")
        excluded = list(self.campaign.excluded_keywords or [])
        ruled: dict[int, str] = {}
        for i, g in enumerate(kept):
            verdict = "mismatch" if excluded_hit(g.all, excluded) else rule_verdict(rule, g.all)
            if verdict:
                ruled[i] = verdict
        rest = [i for i in range(len(kept)) if i not in ruled]
        ai = await self._people_ai() if self.campaign.industry and rest else None
        verdicts = dict(ruled)
        if ai is not None:
            found, cost, failed = await judge_industry(ai, [kept[i].all for i in rest], self._target_brief(), place_en)
            self._record_usage(ai.provider or "ai", "relevance", cost)
            verdicts.update({rest[i]: v for i, v in found.items()})
            if failed:
                self.partial_reasons.append(f"Industry check unavailable for {failed} businesses")
        elif rest and self.campaign.industry:
            log.warning("industry check skipped: no AI provider", extra={"campaign": str(self.campaign.id)})
        dropped["industry"] = sum(1 for v in verdicts.values() if v == "mismatch")
        ranked = [(verdicts.get(i), g) for i, g in enumerate(kept) if verdicts.get(i) != "mismatch"]
        ranked.sort(key=lambda row: _evidence_rank(row[0], row[1]), reverse=True)
        kept = [g for _, g in ranked]
        self._undecided_keys = {g.key for v, g in ranked if v != "match"} if ai is not None else set()
        total = sum(dropped.values())
        if total:
            await self.event(
                Stage.NORMALIZATION,
                "relevance_filtered",
                f"{total} businesses dropped as not matching the request "
                f"({dropped['industry']} other kind of business, {dropped['far']} outside the city, "
                f"{dropped['closed']} closed)",
                data=dropped,
                t="relevance_filtered",
                p={"total": total, **dropped},
            )
        return kept

    def _target_brief(self) -> str:
        c = self.campaign
        spec = c.research_spec or {}
        return target_brief(
            c.industry or "",
            industry_label(c.industry or ""),
            c.nl_query,
            list(c.keywords or []),
            list(c.excluded_keywords or []),
            str(spec.get("must_be") or ""),
            list(spec.get("must_not_be") or []),
        )

    async def _keep_kind(self, lead: CampaignLead, business: Business, res: WebsiteResearch | None) -> bool:
        """A business the listing could not settle is judged on its own website and profiles before any credit is
        charged. Still unproven means not delivered and not charged: a wrong client costs the customer money."""
        undecided = self.checkpoint.get("undecided_businesses") or []
        if str(business.id) not in undecided or lead.delivery == dlv.DELIVERED:
            return True
        ai = await self._people_ai()
        if ai is None:
            return True
        facts = [business.description or ""]
        if res is not None:
            facts += [res.title or "", res.description or "", *(p.excerpt[:800] for p in res.pages[:3])]
        place_en, _ = place_names(self.campaign.country, self.campaign.city, self.campaign.region)
        verdict, cost = await judge_site(ai, self._target_brief(), place_en, business.name, facts)
        self._record_usage(ai.provider or "ai", "relevance", cost)
        if verdict == "match":
            return True
        self._wrong_kind += 1
        await self._drop_lead(lead, business)
        return False

    async def _drop_lead(self, lead: CampaignLead, business: Business) -> None:
        """Take a rejected lead out of this campaign. The business leaves the workspace too only when this
        campaign brought it in and no other campaign holds it."""
        others = await self.db.scalar(
            select(func.count()).where(CampaignLead.business_id == business.id, CampaignLead.id != lead.id)
        )
        if not lead.pre_existing and not others:
            business.deleted_at = datetime.now(UTC)
        await self.db.delete(lead)
        await self.db.flush()

    # ------------------------------------------------------------------ location (enrichment/location.py)

    def _location_matters(self, providers: set[str]) -> bool:
        """Only discovered businesses of a campaign aimed at a city/governorate are checked; lists the user
        supplied (manual URLs, imports) and demo runs are kept as they are."""
        return (
            not self.campaign.is_demo
            and bool(self.campaign.city or self.campaign.region)
            and not providers <= USER_SOURCES
        )

    def _place_names(self):  # noqa: ANN202
        return place_names_for(self.campaign.country, self.campaign.city, self.campaign.region)

    def _judge_listing(self, items: list[BusinessCandidate]):  # noqa: ANN202
        texts = [(t, c.source_provider) for c in items for t in (c.address, c.description, c.source_title, c.name)]
        return judge_location(self._place, self._place_names(), points=listing_points(items), texts=texts)

    async def _location_verdict(self, business: Business, res: WebsiteResearch | None):  # noqa: ANN202
        """Where the business is, from every source we hold after enrichment: listing points, the site's map
        coordinates and address, contact page, social bios and search snippets; the written address is placed
        on the map when nothing else decides."""
        sources = (
            await self.db.execute(
                select(
                    BusinessSource.provider_key, BusinessSource.raw, BusinessSource.snippet, BusinessSource.title
                ).where(BusinessSource.business_id == business.id)
            )
        ).all()
        points: list[tuple[float, float, str]] = []
        texts: list[tuple[str, str]] = []
        for provider, raw, snippet, title in sources:
            raw = raw or {}
            lat, lon = raw.get("lat"), raw.get("lng", raw.get("lon"))
            try:
                if lat is not None and lon is not None:
                    points.append((float(lat), float(lon), provider))
            except (TypeError, ValueError):
                pass
            texts += [(snippet or "", provider), (title or "", provider)]
        if res is not None:
            points += [(lat, lon, "website map") for lat, lon in res.coordinates]
            texts.append((res.address or "", "website address"))
            texts += [(p.excerpt, "contact page") for p in res.pages if p.kind == "contact"]
        texts.append((business.address or "", "listing address"))
        bios = await self.db.scalars(
            select(BusinessEvidence.excerpt).where(
                BusinessEvidence.business_id == business.id, BusinessEvidence.kind == "social_profile"
            )
        )
        texts += [(b or "", "social bio") for b in bios]
        texts.append((business.name, "business name"))
        verdict = judge_location(self._place, self._place_names(), points=points, texts=texts)
        if verdict.status == "unknown" and self._place is not None and self._place.exact:
            for address in dict.fromkeys(a for a in (res.address if res else None, business.address) if a):
                point = await geo.geocode_address(self.campaign.country, address)
                if point is not None:
                    verdict = judge_location(
                        self._place, self._place_names(), points=[(point[0], point[1], "address on the map")]
                    )
                    break
        return verdict

    async def _keep_in_place(self, lead: CampaignLead, business: Business, res: WebsiteResearch | None) -> bool:
        """Strict location rule: a discovered business stays only with evidence that it is in the campaign's
        place. Otherwise it leaves the campaign before decision makers are searched and before any credit is
        charged (a business this campaign created is removed from the workspace too)."""
        if not self._location_matters({lead.discovered_via}) or lead.delivery == dlv.DELIVERED:
            return True
        verdict = await self._location_verdict(business, res)
        strict = self._place is not None and self._place.exact  # the place itself was located
        if verdict.status == "inside" or (verdict.status == "unknown" and not strict):
            if verdict.status == "inside" and self.campaign.city:
                business.city = self.campaign.city
            return True
        self._out_of_place[verdict.status] = self._out_of_place.get(verdict.status, 0) + 1
        await self._drop_lead(lead, business)
        return False

    async def _save_listing_contacts(self, business: Business, items: list[BusinessCandidate]) -> None:
        """Phone/email/social links published on the source listing itself (Maps, OSM, imported rows)."""
        sets = await self._suppression()
        for item in items:
            label = item.source_provider
            if item.phone:
                phone = normalize_phone(item.phone, item.country)
                if phone:
                    await self._upsert_contact(
                        business,
                        ContactFinding(
                            ContactType.PHONE,
                            phone,
                            phone,
                            item.source_url,
                            subtype="listing",
                            confidence=0.75,
                            source_provider=label,
                        ),
                        sets,
                    )
            if item.email:
                email = normalize_email(item.email)
                if email:
                    subtype, conf, restriction = classify_email(email, business.normalized_domain)
                    await self._upsert_contact(
                        business,
                        ContactFinding(
                            ContactType.EMAIL,
                            email,
                            email,
                            item.source_url,
                            subtype=subtype,
                            confidence=conf,
                            usage_restrictions=restriction,
                            source_provider=label,
                        ),
                        sets,
                    )
            for url in item.social_urls:
                platform, canon = social_profile_url(url)
                if platform:
                    await self._upsert_contact(
                        business,
                        ContactFinding(
                            ContactType.SOCIAL,
                            canon,
                            canon.lower(),
                            item.source_url,
                            subtype=platform,
                            confidence=0.7,
                            source_provider=label,
                        ),
                        sets,
                    )

    async def _save_listing_evidence(self, business: Business, items: list[BusinessCandidate]) -> None:
        """Facts shown on a map listing (rating, reviews, category, hours) as citable evidence."""
        for item in items:
            if item.source_provider not in ("google_maps", "osm", "directories"):
                continue
            raw = item.raw
            parts = []
            if raw.get("rating") is not None:
                reviews = f" ({raw['reviews']:,} reviews)" if raw.get("reviews") else ""
                parts.append(f"Rating {raw['rating']}{reviews}")
            if raw.get("category"):
                parts.append(f"Category: {raw['category']}")
            hours = raw.get("hours") or raw.get("opening_hours")
            if hours:
                parts.append(f"Hours: {hours}")
            if not parts:
                continue
            await self.db.execute(
                delete(BusinessEvidence).where(
                    BusinessEvidence.business_id == business.id,
                    BusinessEvidence.kind == "listing",
                    BusinessEvidence.url == item.source_url,
                )
            )
            label = "Google Maps" if item.source_provider == "google_maps" else "OpenStreetMap"
            self.db.add(
                BusinessEvidence(
                    business_id=business.id,
                    kind="listing",
                    signal_key=f"listing:{item.source_provider}",
                    url=item.source_url,
                    title=f"{label} listing",
                    excerpt=" · ".join(parts)[:2000],
                    observed=True,
                    captured_at=datetime.now(UTC),
                )
            )

    async def _suppression(self) -> dict[str, set[str]]:
        if not hasattr(self, "_sets_cache"):
            self._sets_cache = await suppression_sets(self.db, self.campaign.workspace_id)
        return self._sets_cache

    def _remember_demo(self, profile: dict) -> None:
        self.demo_profiles[profile["domain"]] = profile

    def _site_transport(self) -> httpx.AsyncBaseTransport | None:
        if self.site_transport is not None:
            return self.site_transport
        if self.campaign.is_demo:
            if not self.demo_profiles:
                for p in self.checkpoint.get("demo_profiles", []):
                    self._remember_demo(p)
            return DemoSiteTransport(self.demo_profiles, self.campaign.country)
        return None

    async def _pending_leads(
        self, flag: str, states: tuple[str, ...] = dlv.IN_PLAY
    ) -> list[tuple[CampaignLead, Business]]:
        """Leads of this campaign in one of `states` whose `flag` step is not done yet. Analysis and scoring only
        spend on leads in play (reachable, or already delivered); never on the unresearched pool."""
        col = getattr(CampaignLead, flag)
        q = (
            select(CampaignLead, Business)
            .join(Business, Business.id == CampaignLead.business_id)
            .where(
                CampaignLead.campaign_id == self.campaign.id, col.is_(False), CampaignLead.delivery.in_(states)
            )
            .order_by(CampaignLead.created_at)
        )
        if self.only_business is not None:
            q = q.where(Business.id == self.only_business)
        return list((await self.db.execute(q)).all())

    @staticmethod
    def _research_rank(row: tuple[CampaignLead, Business]) -> tuple[float, int]:
        """Lower runs first: the most promising listing (delivery.promise_score), then a website and published
        contacts, which make a lead quick and likely to pay off."""
        lead, business = row
        return (-float(lead.promise or 0), -(2 * bool(business.website_url) + bool(business.contact_count)))

    async def _outstanding(self) -> int:
        """Leads still owed to the client in this campaign (requested minus delivered)."""
        delivered = await dlv.count_in(self.db, self.campaign.id, dlv.DELIVERED)
        return max(0, int(self.settings["target_count"]) - delivered)

    async def _research_room(self) -> int:
        """How many more leads this run still has to bring in: what is owed, never more than the balance can pay
        for. Stops the run at zero credits."""
        owed = await self._outstanding()
        if owed <= 0:
            return 0
        room = await self._credit_room()
        return owed if room is None else min(owed, room)

    async def _classify(self, lead: CampaignLead, business: Business) -> None:
        """After research: reachable leads join the pool the client is served from; the rest are never shown."""
        if lead.delivery == dlv.DELIVERED:
            return
        reachable = await credit_svc.has_usable_contact(self.db, business.id)
        lead.delivery = dlv.READY if reachable else dlv.NO_CONTACT

    async def _classify_listings(self) -> None:
        """Enrichment off: listings are judged on the contacts they came with, most promising first, and each
        reachable one is analysed, scored and delivered the same way as a researched one."""
        rows = sorted(await self._pending_leads("enriched", (dlv.PENDING,)), key=self._research_rank)
        for lead, business in rows:
            await self.check_control()
            if await self._research_room() <= 0:
                break
            await self._classify(lead, business)
            await self.db.commit()
            if lead.delivery == dlv.READY:
                await self._finish_lead(lead, business)

    async def _note_first_ready(self) -> None:
        """Once per campaign: the first leads are usable while the rest are still being researched."""
        if self.campaign.is_demo or self.only_business is not None or self.checkpoint.get("first_ready_sent"):
            return
        stats = await self.compute_stats()
        if stats["ready"] < FIRST_READY_LEADS or stats["target"] - stats["ready"] < FIRST_READY_MIN_LEFT:
            return
        self._set_checkpoint(first_ready_sent=True)
        await campaign_first_ready(self.db, self.campaign, stats["ready"])
        await self.db.commit()

    async def stage_enrichment(self) -> None:
        # Stable sort: equally ranked leads keep their discovery order. Delivered leads come back here only when a
        # retry reset them; they are re-researched but stay delivered.
        leads = sorted(
            await self._pending_leads("enriched", (dlv.PENDING, dlv.DELIVERED)), key=self._research_rank
        )
        transport = self._site_transport()
        conc = max(1, min(int(self.settings["concurrency"]), 10))
        hunter_ctx = None
        if not self.campaign.is_demo:
            state = await provider_svc.provider_state(self.db, self.campaign.workspace_id, "hunter")
            if state.status.value == "connected":
                hunter_ctx = await provider_svc.build_context(
                    self.db, self.campaign.workspace_id, "hunter", self.campaign.id
                )
            elif self.settings["email_verification"]:
                self.partial_reasons.append("Email verification unavailable (Hunter not connected)")
                await self.event(
                    Stage.CONTACT_ENRICHMENT,
                    "provider_unavailable",
                    "Email verification requested but Hunter is not connected; emails stay unverified.",
                    level="warning",
                    provider_key="hunter",
                    t="hunter_not_connected",
                )
        sets = await suppression_sets(self.db, self.campaign.workspace_id)
        if not self.campaign.is_demo:
            await self._target_roles()  # before the concurrent website visits, which read it
            self._place = await geo.locate(self.campaign.country, self.campaign.city, self.campaign.region)
        social = await self._social_source()
        try:
            await self._enrich_batches(leads, conc, transport, hunter_ctx, sets, social)
            if social is not None and self._social_deferred:
                await self._retry_deferred_social(social, transport, sets)
        finally:
            if social is not None and social is not self.page_source:
                await social.close()
        await self._complete_stage(Stage.COMPANY_ENRICHMENT)
        await self._complete_stage(Stage.CONTACT_ENRICHMENT)
        if self._people_found:
            await self.event(
                Stage.CONTACT_ENRICHMENT,
                "decision_makers_done",
                f"Decision maker identified for {self._people_found} businesses "
                f"({self._direct_found} with a direct email/phone)",
                t="decision_makers_done",
                p={"count": self._people_found, "direct": self._direct_found},
            )
        if self._wrong_kind:
            await self.event(
                Stage.COMPANY_ENRICHMENT,
                "relevance_filtered",
                f"{self._wrong_kind} businesses dropped after reading their sites: not what was asked for",
                data={"industry": self._wrong_kind},
                t="relevance_filtered",
                p={"total": self._wrong_kind, "industry": self._wrong_kind, "far": 0, "closed": 0},
            )
        if self._out_of_place:
            outside, unknown = self._out_of_place.get("outside", 0), self._out_of_place.get("unknown", 0)
            await self.event(
                Stage.COMPANY_ENRICHMENT,
                "location_filtered",
                f"{outside + unknown} businesses removed: {outside} outside the requested place, {unknown} with no "
                "evidence of being there",
                data=self._out_of_place,
                t="location_filtered",
                p={"total": outside + unknown, "outside": outside, "unknown": unknown},
            )
        if self._people_rejected:
            await self.event(
                Stage.CONTACT_ENRICHMENT,
                "decision_makers_rejected",
                f"{self._people_rejected} possible decision makers were not delivered because they could not be "
                "verified",
                t="decision_makers_rejected",
                p={"count": self._people_rejected},
            )
        if self._search_found:
            await self.event(
                Stage.CONTACT_ENRICHMENT,
                "social_search_done",
                f"Search by name found {self._search_found} social profiles",
                t="social_search_done",
                p={"count": self._search_found},
            )
        await self.event(
            Stage.CONTACT_ENRICHMENT, "stage_done", "Company and contact enrichment completed", t="enrichment_done"
        )
        await self.push_progress(force=True)

    async def _social_source(self) -> PageSource | None:
        s = get_settings()
        if self.campaign.is_demo or not (s.scraping_enabled and s.social_enrichment_enabled):
            return None
        self._sessions = await load_sessions(self.db, self.campaign.workspace_id)
        if self.page_source is not None:
            return self.page_source
        return BrowserSession(self.campaign.country, sessions=self._sessions, place=self._place)

    async def _use_session(self, platform: str | None) -> bool:
        """Whether this profile visit should go through the user's linked account (within today's cap)."""
        sessions = getattr(self, "_sessions", {})
        if not platform or platform not in sessions:
            return False
        if await take_quota(self.campaign.workspace_id, platform, daily_limit(platform)):
            return True
        if platform not in self.__dict__.setdefault("_quota_warned", set()):
            self._quota_warned.add(platform)
            await self.event(
                Stage.CONTACT_ENRICHMENT,
                "session_quota",
                f"Daily {platform} page limit for the linked account reached; continuing logged out.",
                level="warning",
                t="session_quota",
                p={"platform": platform},
            )
        return False

    async def _retry_deferred_social(
        self, social: PageSource, transport: httpx.AsyncBaseTransport | None, sets: dict[str, set[str]]
    ) -> None:
        """Read the social profiles postponed while Chromium was busy, now that the website visits are done."""
        deferred, self._social_deferred = self._social_deferred, []
        self._social_paused = False  # one more launch attempt; a second failure turns the source off
        for business in deferred:
            if self._social_blocked:
                break
            await self.check_control()
            await self.push_progress(
                activity=f"Social profiles of {business.name}",
                provider="social",
                activity_t=("social_profiles", {"name": business.name}),
            )
            had_website = bool(business.website_url)
            await self._social_enrich(business, social, sets)
            if self._social_paused:  # deferred again by the first lead: the retry failed for the whole run
                self._social_blocked = True
                break
            if not had_website and business.website_url:
                try:
                    await self._save_research(business, await self._research(business, transport), sets)
                except Exception as exc:  # noqa: BLE001 - keep the lead; its listing data is already saved
                    log.info("adopted website not read", extra={"business": str(business.id), "error": str(exc)[:200]})
            await self._refresh_contact_flags(business)
            await self.db.commit()

    async def _enrich_batches(
        self,
        leads: list[tuple[CampaignLead, Business]],
        conc: int,
        transport: httpx.AsyncBaseTransport | None,
        hunter_ctx: Any,
        sets: dict[str, set[str]],
        social: PageSource | None,
    ) -> None:
        i = 0
        while i < len(leads):
            await self.check_control()
            # Research only until what is owed has been delivered; the rest stays PENDING (never researched,
            # never shown, never charged) for a later "get more".
            need = await self._research_room()
            if need <= 0:  # only delivered leads reset by a retry are left to redo
                leads = leads[:i] + [row for row in leads[i:] if row[0].delivery == dlv.DELIVERED]
                if i >= len(leads):
                    break
            size = min(conc, need) if need > 0 else conc
            batch = leads[i : i + size]
            i += size
            await self.push_progress(
                activity=f"Researching {batch[0][1].name}",
                provider="website",
                activity_t=("researching", {"name": batch[0][1].name}),
            )
            results = await asyncio.gather(*[self._research(b, transport) for _, b in batch], return_exceptions=True)
            for (lead, business), res in zip(batch, results, strict=True):
                if isinstance(res, BaseException):
                    lead.processing_error = f"enrichment: {type(res).__name__}: {res}"[:500]
                    if not await self._keep_kind(lead, business, None):
                        continue
                    if not await self._keep_in_place(lead, business, None):
                        continue
                    await self._classify(lead, business)  # its listing contacts may still reach it
                    lead.enriched = True
                    await self.event(
                        Stage.COMPANY_ENRICHMENT,
                        "lead_failed",
                        f"Could not research {business.name}: {res}",
                        level="warning",
                        t="research_failed",
                        p={"name": business.name, "error": str(res)},
                    )
                    continue
                await self._save_research(business, res, sets)
                if social is not None and not self._social_blocked:
                    # After the website visit, so profiles linked from the site are known too.
                    await self.push_progress(
                        activity=f"Social profiles of {business.name}",
                        provider="social",
                        activity_t=("social_profiles", {"name": business.name}),
                    )
                    had_website = bool(business.website_url)
                    await self._social_search(business, sets)
                    if self._social_paused:
                        self._social_deferred.append(business)
                    else:
                        await self._social_enrich(business, social, sets)
                    if not had_website and business.website_url:  # website adopted from the business's own profile
                        try:
                            await self._save_research(business, await self._research(business, transport), sets)
                        except Exception as exc:  # noqa: BLE001 - keep the lead; record why the site was not read
                            lead.processing_error = f"enrichment: {type(exc).__name__}: {exc}"[:500]
                if not await self._keep_kind(lead, business, res):
                    continue  # not proven to be what was asked for: not delivered, not charged
                if not await self._keep_in_place(lead, business, res):
                    continue  # outside the campaign's place, or no evidence it is there: not delivered, not charged
                named = await self._decision_makers(business, res, sets)
                if hunter_ctx is not None and business.normalized_domain:
                    # Paid lookups only for leads the free sources could not name a decision maker for.
                    await self._hunter_enrich(business, hunter_ctx, sets, search=not named)
                elif self.campaign.is_demo and self.settings["email_verification"]:
                    await self._demo_verify(business)
                if not self.campaign.is_demo and get_settings().email_mx_check:
                    await self._mx_check(business)
                await self._refresh_contact_flags(business)
                await self._classify(lead, business)
                lead.enriched = True
            await self.db.commit()
            for lead, business in batch:
                if lead in self.db and lead.delivery == dlv.READY and business.deleted_at is None:  # not dropped
                    await self.check_control()
                    await self._finish_lead(lead, business)

    async def _people_ai(self) -> AIService | None:
        if self._ai_for_people is False:
            creds = {}
            for key in AI_PROVIDERS:
                state = await provider_svc.provider_state(self.db, self.campaign.workspace_id, key)
                if state.status == ProviderStatus.CONNECTED:
                    creds[key] = (await provider_svc.credentials_for(self.db, self.campaign.workspace_id, key))[0]
            ai = AIService(creds)
            self._ai_for_people = ai if ai.available else None
        return self._ai_for_people or None

    def _record_usage(self, provider_key: str, operation: str, cost: float, units: int = 1) -> None:
        self.db.add(
            ProviderUsage(
                workspace_id=self.campaign.workspace_id,
                campaign_id=self.campaign.id,
                provider_key=provider_key,
                operation=operation,
                units=units,
                cost_usd=cost * units,
                success=True,
                status_code=200,
            )
        )

    async def _target_roles(self) -> tuple[str, ...]:
        """Who to reach at each prospect: roles the campaign asked for, who buys what this workspace sells,
        and who runs the prospect's kind of business (owners/founders/CEOs are always looked for too)."""
        if self._roles is None:
            spec = self.campaign.research_spec or {}
            category = await self.db.scalar(
                select(WorkspaceProfile.business_category).where(
                    WorkspaceProfile.workspace_id == self.campaign.workspace_id
                )
            )
            extra = [str(r) for r in spec.get("decision_roles") or [] if r]
            self._roles = tuple(decision_roles(self.campaign.industry, category, extra))
        return self._roles

    async def _decision_makers(
        self, business: Business, res: WebsiteResearch | None, sets: dict[str, set[str]]
    ) -> bool:
        """Name who decides at the business, prove it, and find how to reach that person directly. Always on.

        Candidates (cheapest and most certain first): the site's schema.org data, team/about pages and the
        contacts printed next to each name; social bios; LinkedIn results via Brave when the business names
        nobody itself; the AI research council (web-searching models) when nobody is named first-hand; Apollo.
        Then enrichment/verify_people.py keeps only people proven on pages read by us - nobody else is saved.
        Only the verified decision maker gets the person search and the paid finders (Hunter -> Apollo -> Lusha)."""
        if self.campaign.is_demo:
            return False
        roles = await self._target_roles()
        people = list(res.people) if res is not None else []
        pages = [(p.url, p.excerpt) for p in (res.pages if res is not None else []) if p.kind in ("about", "team")]
        if pages and not any(p.source == "structured_data" for p in people):
            ai = await self._people_ai()
            if ai is not None:
                try:
                    found, cost = await extract_with_ai(ai, business.name, pages)
                    people += found
                    self._record_usage(ai.provider or "ai", "decision_makers", cost)
                except Exception as exc:  # noqa: BLE001 - the regex/structured results still stand
                    log.info("decision-maker AI extraction failed", extra={"error": str(exc)[:200]})
        bios = await self.db.execute(
            select(BusinessEvidence.url, BusinessEvidence.excerpt, BusinessEvidence.signal_key).where(
                BusinessEvidence.business_id == business.id,
                BusinessEvidence.kind == "social_profile",
                BusinessEvidence.observed.is_(True),
            )
        )
        for url, excerpt, signal_key in bios.all():
            platform = (signal_key or "social:social").split(":", 1)[1]
            people += from_text(
                excerpt or "",
                url or "",
                platform,
                confidence=0.45,
                extra_roles=roles,
                business_names=(business.name, business.normalized_domain or ""),
            )
        biz = await self._identity(business)
        first_hand = any(dm.rank >= 2 and known_proofs(dm, biz) for dm in people)
        if not first_hand:
            people += await self._linkedin_people(business, roles)
            people += await self._ai_council(business, biz, roles)
        if not people and business.normalized_domain:
            people = await self._apollo_people(business, roles)
            asked_apollo = True
        else:
            asked_apollo = False
        merged = merge(people, roles)[:4]
        verified, rejected = await self._verify(merged, biz) if merged else ([], 0)
        if not verified and merged and merged[0].rank >= 2 and not merged[0].profiles:
            # One more independent proof may be all the best candidate lacks: their own public accounts.
            await self._person_profiles(business, merged[0])
            verified, rejected = await self._verify(merged, biz)
        if not verified and not asked_apollo and business.normalized_domain:
            # Nobody named so far could be proven: ask who runs the domain, then prove that person the same way.
            extra = await self._apollo_people(business, roles)
            if extra:
                merged = merge([*people, *extra], roles)[:4]
                verified, rejected = await self._verify(merged, biz)
        self._people_rejected += rejected
        if not verified:
            return False
        verified = verified[:3]
        emails = (
            await self.db.execute(
                select(BusinessContact.normalized_value, BusinessContact.source_url).where(
                    BusinessContact.business_id == business.id, BusinessContact.type == ContactType.EMAIL
                )
            )
        ).all()
        attach_known_emails([dm for dm, _ in verified], [(e, u or "") for e, u in emails], business.normalized_domain)
        top = verified[0][0]
        await self._person_profiles(business, top)
        if not top.complete:
            await self._paid_contact(business, top)
        if not top.has_direct_contact:
            # The best person has no reachable channel anywhere: the next verified people may have one.
            for dm, _ in verified[1:]:
                await self._person_profiles(business, dm)
                if not dm.has_direct_contact:
                    await self._paid_contact(business, dm)
                if dm.has_direct_contact:
                    break
        await self._truecaller(business, [dm for dm, _ in verified])
        for dm, verdict in verified:
            await self._save_person(business, dm, sets, verdict)
        self._people_found += 1
        if any(dm.has_direct_contact for dm, _ in verified):
            self._direct_found += 1
        return True

    async def _identity(self, business: Business) -> BusinessIdentity:
        """Who the business is, for telling its people from namesakes: name, site, place, phone, own accounts."""
        socials = (
            await self.db.execute(
                select(BusinessContact.value, BusinessContact.confidence).where(
                    BusinessContact.business_id == business.id,
                    BusinessContact.type == ContactType.SOCIAL,
                    BusinessContact.person_name.is_(None),
                )
            )
        ).all()
        own = [v for v, conf in socials if conf >= STRONG_CONFIDENCE]  # found-by-name guesses are not its own
        phone = await self.db.scalar(
            select(BusinessContact.normalized_value)
            .where(
                BusinessContact.business_id == business.id,
                BusinessContact.type == ContactType.PHONE,
                BusinessContact.person_name.is_(None),
            )
            .limit(1)
        )
        return BusinessIdentity(
            name=business.name,
            domain=business.normalized_domain,
            city=business.city or self.campaign.city,
            country=business.country or self.campaign.country,
            phone=phone,
            handles=[v.rstrip("/").rsplit("/", 1)[-1].lstrip("@") for v in own],
            profiles={v.lower().rstrip("/") for v in own},
        )

    async def _verify(
        self, people: list[DecisionMaker], biz: BusinessIdentity
    ) -> tuple[list[tuple[DecisionMaker, Verdict]], int]:
        ai = await self._people_ai()
        transport = self._site_transport()
        verified, cost, rejected = await verify_people(
            people, biz, ai=ai, transport=transport, skip_dns_check=transport is not None and self.campaign.is_demo
        )
        if cost and ai is not None:
            self._record_usage(ai.provider or "ai", "decision_maker_check", cost)
        return verified, rejected

    async def _council_keys(self) -> dict[str, str]:
        if self._council is None:
            self._council = {}
            for key in COUNCIL:
                state = await provider_svc.provider_state(self.db, self.campaign.workspace_id, key)
                if state.status == ProviderStatus.CONNECTED:
                    creds = (await provider_svc.credentials_for(self.db, self.campaign.workspace_id, key))[0]
                    if creds.get("api_key"):
                        self._council[key] = creds["api_key"]
        return {k: v for k, v in self._council.items() if k not in self._council_off}

    async def _ai_council(
        self, business: Business, biz: BusinessIdentity, roles: tuple[str, ...]
    ) -> list[DecisionMaker]:
        """Ask the connected web-searching models who runs the business (answers cached per business). Only
        businesses with a usable contact are asked, so the cost goes to leads that can be delivered."""
        keys = await self._council_keys()
        if not keys or self._council_blocked:
            return []
        usable = await self.db.scalar(
            select(func.count()).where(
                BusinessContact.business_id == business.id,
                BusinessContact.type.in_([ContactType.EMAIL, ContactType.PHONE, ContactType.WHATSAPP]),
                BusinessContact.verification_status != VerificationStatus.INVALID,
            )
        )
        if not usable:
            return []
        s = get_settings()
        cache_key = f"council:{business.id}"
        answers = await _cache_get(cache_key)
        if answers is None:
            if not await take_quota(self.campaign.workspace_id, "ai_council", s.ai_council_daily_limit):
                self._council_blocked = True
                await self.event(
                    Stage.CONTACT_ENRICHMENT,
                    "ai_council_limit",
                    "Daily limit of AI research reached; remaining decision makers use the other sources.",
                    level="warning",
                    t="ai_council_limit",
                )
                return []
            identity = {**biz.as_dict(), "category": business.industry, "address": business.address}
            answers = await ask_council(keys, identity, transport=self.council_transport)
            for a in answers:
                if a.error:
                    if "API key" in a.error or "balance" in a.error:
                        self._council_off.add(a.provider)  # account problem: stop asking it this run
                        await self._finder_event(a.provider, "people_finder_error", f"{a.provider}: {a.error}")
                    continue
                self._record_usage(a.provider, "ai_council", a.cost_usd)
            await _cache_set(cache_key, dump_answers(answers), s.ai_council_cache_days * 86400)
        return to_candidates(answers, roles)

    async def _linkedin_people(self, business: Business, roles: tuple[str, ...]) -> list[DecisionMaker]:
        if self._people_search_blocked:
            return []
        key = await self._search_key()
        limit = get_settings().person_search_daily_limit
        if not key or not await take_quota(self.campaign.workspace_id, "people_search", limit):
            return []
        try:
            people = await search_linkedin(
                business.name,
                key,
                transport=self.search_transport,
                roles=roles,
                place=self._place,
                domain=business.normalized_domain,
            )
            self._record_usage("brave", "people_search", get_settings().cost_brave_per_request)
            return people
        except SearchBlocked as exc:
            self._people_search_blocked = True
            log.info("people search stopped", extra={"error": str(exc)[:200]})
        except httpx.HTTPError as exc:
            log.info("people search failed", extra={"error": str(exc)[:200]})
        return []

    async def _person_profiles(self, business: Business, dm: DecisionMaker) -> None:
        """The decision maker's own LinkedIn/Instagram/X/Facebook accounts, searched by name + business."""
        s = get_settings()
        if self._person_search_blocked:
            return
        platforms = [
            p.strip() for p in s.person_search_platforms.split(",") if p.strip() and p.strip() not in dm.profiles
        ]
        key = await self._search_key() if platforms else None
        if not key:
            return
        if not await take_quota(self.campaign.workspace_id, "person_search", s.person_search_daily_limit):
            self._person_search_blocked = True
            return
        handles = [
            v.rstrip("/").rsplit("/", 1)[-1].lstrip("@")
            for v in await self.db.scalars(
                select(BusinessContact.value).where(
                    BusinessContact.business_id == business.id, BusinessContact.type == ContactType.SOCIAL
                )
            )
        ]
        try:
            calls = await search_person_profiles(
                dm,
                business.name,
                platforms,
                key,
                country=business.country,
                domain=business.normalized_domain,
                handles=handles,
                transport=self.search_transport,
                place=self._place,
                shared=await self._business_lines(business),
            )
            if calls:
                self._record_usage("brave", "person_search", s.cost_brave_per_request, units=calls)
        except SearchBlocked as exc:
            self._person_search_blocked = True
            log.info("person search stopped", extra={"error": str(exc)[:200]})
        except httpx.HTTPError as exc:
            log.info("person search failed", extra={"error": str(exc)[:200]})

    async def _business_lines(self, business: Business) -> set[str]:
        """The business's general phone/email values (not tied to a person): never a person's direct line."""
        rows = await self.db.scalars(
            select(BusinessContact.normalized_value).where(
                BusinessContact.business_id == business.id,
                BusinessContact.type.in_([ContactType.EMAIL, ContactType.PHONE, ContactType.WHATSAPP]),
                BusinessContact.person_name.is_(None),
            )
        )
        return set(rows)

    async def _people_finders(self) -> list[tuple[str, Any]]:
        """Connected paid people finders in the configured order, each with its provider context."""
        if self._finders is None:
            self._finders = []
            for key in people_finders.finder_order():
                state = await provider_svc.provider_state(self.db, self.campaign.workspace_id, key)
                if state.status == ProviderStatus.CONNECTED:
                    ctx = await provider_svc.build_context(self.db, self.campaign.workspace_id, key, self.campaign.id)
                    self._finders.append((key, ctx))
        return [(k, c) for k, c in self._finders if k not in self._finder_off]

    async def _paid_contact(self, business: Business, dm: DecisionMaker) -> None:
        """Ask every connected finder in turn until the person's work email, personal email and phone are all
        known (one finder rarely has all three), instead of stopping at the first answer."""
        for key, ctx in await self._people_finders():
            if dm.complete:
                return
            if key == "hunter" and (not business.normalized_domain or dm.email):
                continue  # Hunter only finds work addresses
            try:
                if await people_finders.find_contact(
                    key,
                    ctx,
                    dm,
                    domain=business.normalized_domain,
                    company=business.name,
                    country=business.country,
                    transport=self.finder_transport,
                ):
                    continue
            except RateLimited:
                self._finder_off.add(key)
                await provider_svc.mark_rate_limited(self.campaign.workspace_id, key, 60)
                await self._finder_event(key, "people_finder_rate_limited", f"{key} rate limited; skipped for this run")
            except ProviderError as exc:
                if exc.status_code in (401, 402, 403):
                    self._finder_off.add(key)  # account problem: no point asking again this run
                    await self._finder_event(key, "people_finder_error", f"{key}: {exc}")
                log.info("people finder failed", extra={"provider": key, "error": str(exc)[:200]})
            except httpx.HTTPError as exc:
                log.info("people finder failed", extra={"provider": key, "error": str(exc)[:200]})

    async def _truecaller(self, business: Business, people: list[DecisionMaker]) -> None:
        """Truecaller caller ID (enrichment/truecaller.py), when connected: confirm the people's phones by the
        name registered to them, and give a business mobile line to the decision maker it is registered to."""
        if self.campaign.is_demo or "truecaller" in self._finder_off:
            return
        ws = self.campaign.workspace_id
        if self._caller_id is False:
            self._caller_id = None
            state = await provider_svc.provider_state(self.db, ws, "truecaller")
            if state.status == ProviderStatus.CONNECTED:
                ctx = await provider_svc.build_context(self.db, ws, "truecaller", self.campaign.id)
                limit = get_settings().truecaller_daily_limit
                self._caller_id = truecaller.TruecallerCheck(ctx, lambda: take_quota(ws, "truecaller", limit))
        check = self._caller_id
        if not isinstance(check, truecaller.TruecallerCheck):
            return
        try:
            for dm in people:
                await check.confirm(dm)
            lines = sorted(v for v in await self._business_lines(business) if v.startswith("+"))
            await check.claim(people, lines, business.country, get_settings().truecaller_lines_per_business)
        except truecaller.DailyLimitReached:
            self._finder_off.add("truecaller")
            await self._finder_event("truecaller", "people_finder_rate_limited", "Truecaller daily limit reached")
        except RateLimited:
            self._finder_off.add("truecaller")
            await provider_svc.mark_rate_limited(ws, "truecaller", 600)
            await self._finder_event("truecaller", "people_finder_rate_limited", "Truecaller rate limited")
        except ProviderError as exc:
            if exc.status_code in (401, 403) or not exc.retryable:
                self._finder_off.add("truecaller")
                await self._finder_event("truecaller", "people_finder_error", f"truecaller: {exc}")
            log.info("truecaller failed", extra={"error": str(exc)[:200]})
        except httpx.HTTPError as exc:
            log.info("truecaller failed", extra={"error": str(exc)[:200]})

    async def _apollo_people(self, business: Business, roles: tuple[str, ...]) -> list[DecisionMaker]:
        finders = dict(await self._people_finders())
        if "apollo" not in finders:
            return []
        titles = [r for r in roles if r.isascii()]
        try:
            return await people_finders.apollo_name_people(
                finders["apollo"], business.normalized_domain, titles, business.country, self.finder_transport
            )
        except (ProviderError, httpx.HTTPError) as exc:
            if isinstance(exc, ProviderError) and exc.status_code in (401, 402, 403, 429):
                self._finder_off.add("apollo")
            log.info("apollo people search failed", extra={"error": str(exc)[:200]})
            return []

    async def _finder_event(self, key: str, event_type: str, message: str) -> None:
        if f"noted:{key}" in self._finder_off:
            return
        self._finder_off.add(f"noted:{key}")
        await self.event(
            Stage.CONTACT_ENRICHMENT,
            event_type,
            message,
            level="warning",
            provider_key=key,
            t=event_type,
            p={"provider": key},
        )

    async def _save_person(
        self, business: Business, dm: DecisionMaker, sets: dict[str, set[str]], verdict: Verdict
    ) -> None:
        """One PERSON row per verified decision maker (with the proof behind it) plus one row per direct
        channel, each tagged with their name."""
        sources = "+".join(dm.sources) if dm.sources else dm.source
        if verdict.role and role_rank(verdict.role) >= dm.rank:
            dm.role = verdict.role[:200]
        dm.confidence = max(dm.confidence, verdict.confidence)
        await self._upsert_contact(
            business,
            ContactFinding(
                ContactType.PERSON,
                dm.email or dm.linkedin_url or dm.name,
                f"person:{dm.key}",
                verdict.proofs[0].url if verdict.proofs else dm.source_url,
                subtype=PERSON_CHANNEL,
                confidence=dm.confidence,
                verification_status=VerificationStatus.VERIFIED,
                usage_restrictions=PERSON_NOTE,
                person_name=dm.name,
                person_role=dm.role,
                source_provider=sources[:40],
            ),
            sets,
        )
        row = await self.db.scalar(
            select(BusinessContact).where(
                BusinessContact.business_id == business.id,
                BusinessContact.type == ContactType.PERSON,
                BusinessContact.normalized_value == f"person:{dm.key}",
            )
        )
        if row is not None:  # also when the row existed from an earlier run: refresh status and proof
            row.verification_status = VerificationStatus.VERIFIED
            row.verified_at = datetime.now(UTC)
            row.confidence = max(row.confidence, dm.confidence)
            row.person_role = dm.role
            row.evidence = {**(row.evidence or {}), **verdict.evidence()}
        channels = [
            (ContactType.EMAIL, "email", dm.email),
            (ContactType.EMAIL, "personal_email", dm.personal_email),
            (ContactType.PHONE, "phone", dm.phone),
            (ContactType.WHATSAPP, "whatsapp", dm.whatsapp),
        ]
        for ctype, kind, value in channels:
            if not value:
                continue
            provider = dm.channel_sources.get(kind) or dm.source
            await self._upsert_person_channel(
                business,
                ContactFinding(
                    ctype,
                    value,
                    value.lower(),
                    dm.channel_urls.get(kind) or dm.source_url,
                    subtype=PERSON_CHANNEL,
                    confidence=min(dm.confidence, 0.85),
                    usage_restrictions=PERSON_NOTE,
                    person_name=dm.name,
                    person_role=dm.role,
                    source_provider=provider[:40],
                ),
                sets,
            )
        for platform, url in dm.profiles.items():
            await self._upsert_person_channel(
                business,
                ContactFinding(
                    ContactType.SOCIAL,
                    url,
                    url.lower(),
                    url,
                    subtype=PERSON_CHANNEL,
                    confidence=min(dm.confidence, 0.7),
                    usage_restrictions=PERSON_NOTE,
                    person_name=dm.name,
                    person_role=f"{dm.role} · {platform}"[:200],
                    source_provider=dm.channel_sources.get(f"profile:{platform}", dm.source)[:40],
                ),
                sets,
            )

    async def _upsert_person_channel(self, business: Business, f: ContactFinding, sets: dict[str, set[str]]) -> None:
        """Like _upsert_contact, but an existing row with the same value (e.g. found on the site as a plain
        business email) is re-labelled as this person's, since the person was named next to it."""
        existing = await self.db.scalar(
            select(BusinessContact).where(
                BusinessContact.business_id == business.id,
                BusinessContact.type == f.type,
                BusinessContact.normalized_value == f.normalized_value,
            )
        )
        if existing is not None and not existing.person_name:
            existing.person_name = f.person_name
            existing.person_role = f.person_role
            existing.subtype = PERSON_CHANNEL
            existing.usage_restrictions = existing.usage_restrictions or f.usage_restrictions
        await self._upsert_contact(business, f, sets)

    async def _search_key(self) -> str | None:
        if self._place is None:  # every search runs from the campaign's own country, even on a resumed run
            self._place = await geo.locate(self.campaign.country, self.campaign.city, self.campaign.region)
        if self._brave_key is False:
            state = await provider_svc.provider_state(self.db, self.campaign.workspace_id, "brave")
            creds = (
                (await provider_svc.credentials_for(self.db, self.campaign.workspace_id, "brave"))[0]
                if state.status == ProviderStatus.CONNECTED
                else {}
            )
            connected = state.status == ProviderStatus.CONNECTED
            self._brave_key = serper.search_key(creds.get("api_key")) if connected else None
        return self._brave_key or None

    async def _social_search(self, business: Business, sets: dict[str, set[str]]) -> None:
        """Look up the business's own profiles by name on platforms it did not link to (see social_search)."""
        s = get_settings()
        if self.campaign.is_demo or not s.social_search_enabled or self._search_blocked:
            return
        wanted = [p.strip() for p in s.social_search_platforms.split(",") if p.strip() in SEARCH_PLATFORMS]
        have = set(
            await self.db.scalars(
                select(BusinessContact.subtype).where(
                    BusinessContact.business_id == business.id, BusinessContact.type == ContactType.SOCIAL
                )
            )
        )
        missing = [p for p in wanted if p not in have]
        if not missing:
            return
        phones = list(
            await self.db.scalars(
                select(BusinessContact.normalized_value).where(
                    BusinessContact.business_id == business.id,
                    BusinessContact.type.in_([ContactType.PHONE, ContactType.WHATSAPP]),
                )
            )
        )
        key = await self._search_key()
        if not key:
            self._search_blocked = True  # checked once per run
            await self.event(
                Stage.CONTACT_ENRICHMENT,
                "social_search_needs_key",
                "Search by name is on but needs a connected Brave Search key; skipped.",
                t="social_search_needs_key",
            )
            return
        for platform in missing:
            if not await take_quota(self.campaign.workspace_id, "social_search", s.social_search_daily_limit):
                self._search_blocked = True
                await self.event(
                    Stage.CONTACT_ENRICHMENT,
                    "social_search_quota",
                    f"Daily social search limit ({s.social_search_daily_limit}) reached; search by name stopped.",
                    level="warning",
                    t="social_search_quota",
                    p={"limit": s.social_search_daily_limit},
                )
                return
            try:
                hits = await web_search(
                    build_query(business.name, business.city, platform),
                    brave_key=key,
                    transport=self.search_transport,
                    place=self._place,
                )
            except SearchBlocked as exc:
                self._search_blocked = True
                await self.event(
                    Stage.CONTACT_ENRICHMENT,
                    "social_search_blocked",
                    f"Social search by name stopped: {exc}",
                    level="warning",
                    t="social_search_blocked",
                    p={"error": str(exc)},
                )
                return
            except httpx.HTTPError as exc:
                log.info("social search failed", extra={"business": business.name, "error": str(exc)[:200]})
                continue
            match = best_match(hits, platform, business.name, domain=business.normalized_domain, phones=phones)
            if match:
                self._search_found += 1
                await self._upsert_contact(
                    business,
                    ContactFinding(
                        ContactType.SOCIAL,
                        match.url,
                        match.url.lower(),
                        match.source_url,
                        subtype=platform,
                        confidence=match.confidence,
                        usage_restrictions=None if match.strong else NAME_ONLY_NOTE,
                        source_provider="social_search",
                    ),
                    sets,
                )

    async def _social_enrich(self, business: Business, source: PageSource, sets: dict[str, set[str]]) -> None:
        """Read the public pages of social profiles this business published. Idempotent per profile URL."""
        rows = await self.db.scalars(
            select(BusinessContact).where(
                BusinessContact.business_id == business.id, BusinessContact.type == ContactType.SOCIAL
            )
        )
        done = set(
            await self.db.scalars(
                select(BusinessEvidence.url).where(
                    BusinessEvidence.business_id == business.id, BusinessEvidence.kind == "social_profile"
                )
            )
        )
        todo = [c for c in rows if c.value not in done and c.subtype in SOCIAL_PLATFORMS]
        for contact in todo[: get_settings().social_profiles_per_business]:
            platform = platform_of(contact.value)
            try:
                profile = await fetch_profile(source, contact.value, logged_in=await self._use_session(platform))
            except SessionExpired as exc:
                self._sessions.pop(exc.platform, None)
                await mark_expired(self.db, self.campaign.workspace_id, exc.platform)
                await self.event(
                    Stage.CONTACT_ENRICHMENT,
                    "session_expired",
                    str(exc),
                    level="warning",
                    t="session_expired",
                    p={"platform": exc.platform},
                )
                continue
            except ScrapeBlocked as exc:
                self._social_blocked = True
                self.partial_reasons.append("Social profile pages blocked automated access")
                await self.event(
                    Stage.CONTACT_ENRICHMENT,
                    "provider_blocked",
                    f"Social enrichment stopped: {exc}",
                    level="warning",
                    t="social_blocked",
                    p={"error": str(exc)},
                )
                return
            except BrowserUnavailable as exc:
                if self._social_paused or exc.reason == "not_installed":
                    self._social_blocked = True  # failed again on the retry, or cannot ever run here
                    self.partial_reasons.append("Social profile pages could not be read: the browser did not start")
                    await self.event(
                        Stage.CONTACT_ENRICHMENT,
                        "provider_unavailable",
                        f"Social enrichment off: {exc}",
                        level="warning",
                        t=f"social_off_{exc.reason}",
                        p={"reason": exc.reason},
                    )
                    return
                self._social_paused = True
                self._social_deferred.append(business)
                await self.event(
                    Stage.CONTACT_ENRICHMENT,
                    "provider_waiting",
                    f"Social profiles postponed until the end of this stage: {exc}",
                    level="info",
                    t="social_deferred",
                    p={"reason": exc.reason},
                )
                return
            except Exception as exc:  # noqa: BLE001 - one bad page must not stop the lead
                log.info("social profile skipped", extra={"url": contact.value, "error": str(exc)[:200]})
                continue
            if profile is None:
                continue
            try:
                excerpt = profile.summary()[:2000]
            except Exception as exc:  # noqa: BLE001 - an odd profile page must not stop the whole run
                log.info("social profile summary failed", extra={"url": contact.value, "error": str(exc)[:200]})
                continue
            self.db.add(
                BusinessEvidence(
                    business_id=business.id,
                    kind="social_profile",
                    signal_key=f"social:{profile.platform}",
                    url=contact.value,
                    title=f"{profile.platform.title()} profile" + (f": {profile.name}" if profile.name else ""),
                    excerpt=excerpt,
                    observed=profile.accessible,
                    captured_at=datetime.now(UTC),
                )
            )
            if not profile.accessible:
                continue
            emails, phones = contacts_in_bio(profile)
            for raw in emails:
                email = normalize_email(raw)
                if email:
                    subtype, conf, restriction = classify_email(email, business.normalized_domain)
                    await self._upsert_contact(
                        business,
                        ContactFinding(
                            ContactType.EMAIL,
                            email,
                            email,
                            profile.url,
                            subtype=subtype,
                            confidence=min(conf, 0.6),
                            usage_restrictions=restriction,
                            source_provider=profile.platform,
                        ),
                        sets,
                    )
            for raw in phones:
                phone = normalize_phone(raw, business.country)
                if phone:
                    await self._upsert_contact(
                        business,
                        ContactFinding(
                            ContactType.PHONE,
                            raw.strip(),
                            phone,
                            profile.url,
                            subtype="social_bio",
                            confidence=0.6,
                            source_provider=profile.platform,
                        ),
                        sets,
                    )
            if profile.website and not business.website_url:
                await self._adopt_website(business, profile.website)

    async def _adopt_website(self, business: Business, url: str) -> None:
        """Use a website a business links from its own profile, unless another record already owns it."""
        domain = business_domain(url)
        if not domain:
            return
        taken = await self.db.scalar(
            select(Business.id).where(
                Business.workspace_id == business.workspace_id,
                Business.normalized_domain == domain,
                Business.deleted_at.is_(None),
            )
        )
        if taken is None:
            business.website_url = homepage_url(url)
            business.normalized_domain = domain

    async def _research(self, business: Business, transport: httpx.AsyncBaseTransport | None) -> WebsiteResearch:
        if not business.website_url:
            return WebsiteResearch(url="", reachable=False, error="No website known")
        return await research_website(
            business.website_url,
            country=business.country,
            max_pages=int(self.settings["max_pages_per_site"]),
            transport=transport,
            skip_dns_check=transport is not None and self.campaign.is_demo,
            roles=self._roles or (),  # resolved once in stage_enrichment (no DB calls inside gather)
            business_names=(business.name, business.normalized_domain or ""),
        )

    async def _save_research(self, business: Business, res: WebsiteResearch, sets: dict[str, set[str]]) -> None:
        now = datetime.now(UTC)
        await self.db.execute(
            delete(BusinessEvidence).where(
                BusinessEvidence.business_id == business.id, BusinessEvidence.kind.not_in(EXTERNAL_EVIDENCE_KINDS)
            )
        )
        for page in res.pages:
            self.db.add(
                BusinessEvidence(
                    business_id=business.id,
                    kind="page",
                    url=page.url,
                    title=page.title,
                    excerpt=page.excerpt[:2000],
                    signal_key=f"page:{page.kind}",
                    captured_at=now,
                )
            )
        for s in res.signals:
            self.db.add(
                BusinessEvidence(
                    business_id=business.id,
                    kind="signal",
                    signal_key=s.key,
                    url=s.url,
                    title=s.label,
                    excerpt=s.excerpt,
                    observed=s.observed,
                    captured_at=now,
                )
            )
        if not res.reachable:
            self.db.add(
                BusinessEvidence(
                    business_id=business.id,
                    kind="error",
                    signal_key="unreachable",
                    url=res.url or None,
                    title="Website not inspected",
                    excerpt=res.error,
                    observed=False,
                    captured_at=now,
                )
            )
        if res.description and not business.description:
            business.description = res.description[:2000]
        if business.name == business.normalized_domain:
            if res.structured_name:
                business.name = res.structured_name
            elif res.title:
                business.name = res.title.split("|")[0].strip()[:300] or business.name
        if res.address and not business.address:
            business.address = res.address
        if res.opening_hours:
            self.db.add(
                BusinessEvidence(
                    business_id=business.id,
                    kind="structured",
                    signal_key="opening_hours",
                    url=res.url,
                    title="Opening hours (schema.org data on the website)",
                    excerpt=res.opening_hours,
                    captured_at=now,
                )
            )
        for finding in res.contacts.contacts:
            await self._upsert_contact(business, finding, sets)
        business.last_enriched_at = now

    async def _upsert_contact(self, business: Business, f: ContactFinding, sets: dict[str, set[str]]) -> None:
        if f.type == ContactType.EMAIL and is_junk_email(f.normalized_value):
            return  # placeholder, image name, tracker id or disposable mailbox: never a lead's contact
        existing = await self.db.scalar(
            select(BusinessContact).where(
                BusinessContact.business_id == business.id,
                BusinessContact.type == f.type,
                BusinessContact.normalized_value == f.normalized_value,
            )
        )
        restriction = f.usage_restrictions
        if business.is_demo:
            restriction = "DEMO: fictional contact value. Not a real business."
        if existing:
            existing.confidence = max(existing.confidence, f.confidence)
            existing.retrieved_at = datetime.now(UTC)
            existing.source_url = existing.source_url or f.source_url
            sources = _sources_of(existing)
            if f.source_provider and _source_family(f.source_provider) not in {_source_family(x) for x in sources}:
                # Another independent source published the same value: it is corroborated.
                existing.evidence = {**(existing.evidence or {}), "sources": [*sources, f.source_provider]}
                existing.confidence = min(0.95, existing.confidence + 0.1)
            return
        self.db.add(
            BusinessContact(
                business_id=business.id,
                type=f.type,
                subtype=f.subtype,
                value=f.value[:500],
                normalized_value=f.normalized_value[:500],
                source_url=f.source_url,
                source_provider=f.source_provider,
                verification_status=f.verification_status,
                confidence=f.confidence,
                usage_restrictions=restriction,
                person_name=f.person_name,
                person_role=f.person_role,
                is_suppressed=contact_is_suppressed(f.type, f.normalized_value, sets),
                evidence={"sources": [f.source_provider]} if f.source_provider else None,
            )
        )
        await self.db.flush()

    async def _hunter_enrich(
        self, business: Business, ctx: Any, sets: dict[str, set[str]], *, search: bool = True
    ) -> None:
        allow_named = True  # decision makers are always delivered (see _decision_makers)
        try:
            async with HunterClient(ctx) as hunter:
                data = (
                    await hunter.domain_search(business.normalized_domain, include_personal=allow_named)
                    if search
                    else {}
                )
                for e in data.get("emails", []):
                    value = (e.get("value") or "").lower()
                    if not value:
                        continue
                    subtype, conf, restriction = classify_email(value, business.normalized_domain)
                    sources = e.get("sources") or []
                    is_person = e.get("type") == "personal"
                    if is_person and not allow_named:
                        continue
                    await self._upsert_contact(
                        business,
                        ContactFinding(
                            type=ContactType.PERSON if is_person else ContactType.EMAIL,
                            value=value,
                            normalized_value=value,
                            source_url=(sources[0].get("uri") if sources else None) or "https://hunter.io",
                            subtype=subtype,
                            confidence=min((e.get("confidence") or 50) / 100, 0.95),
                            usage_restrictions=restriction or "Licensed via Hunter.io; respect Hunter terms of use.",
                            person_name=" ".join(filter(None, [e.get("first_name"), e.get("last_name")])) or None,
                            person_role=e.get("position"),
                            source_provider="hunter",
                        ),
                        sets,
                    )
                if not business.description and data.get("description"):
                    business.description = data["description"][:2000]
                if self.settings["email_verification"]:
                    emails = await self.db.scalars(
                        select(BusinessContact).where(
                            BusinessContact.business_id == business.id,
                            BusinessContact.type == ContactType.EMAIL,
                            BusinessContact.verification_status.in_(
                                [VerificationStatus.DISCOVERED, VerificationStatus.UNVERIFIED]
                            ),
                        )
                    )
                    for contact in list(emails)[:3]:
                        v = await hunter.verify(contact.normalized_value)
                        status = v.get("status")
                        contact.verification_status = {
                            "valid": VerificationStatus.VERIFIED,
                            "invalid": VerificationStatus.INVALID,
                        }.get(status, VerificationStatus.UNVERIFIED)
                        contact.verified_at = datetime.now(UTC)
        except RateLimited:
            self._set_checkpoint(rate_limit_warnings=int(self.checkpoint.get("rate_limit_warnings", 0)) + 1)
            await provider_svc.mark_rate_limited(self.campaign.workspace_id, "hunter", 60)
            await self.event(
                Stage.CONTACT_ENRICHMENT,
                "rate_limited",
                "Hunter rate limited; skipping for this lead",
                level="warning",
                provider_key="hunter",
                t="hunter_rate_limited",
            )
        except (ProviderError, httpx.HTTPError) as exc:
            await self.event(
                Stage.CONTACT_ENRICHMENT,
                "provider_error",
                f"Hunter: {exc}",
                level="warning",
                provider_key="hunter",
                t="hunter_error",
                p={"error": str(exc)},
            )

    async def _mx_check(self, business: Business) -> None:
        """Mark emails whose domain cannot receive mail as invalid. Never upgrades anything to 'verified'.

        Email rows only: a PERSON row's value is "person:<key>", which has no mail domain to check."""
        await self.db.flush()
        emails = await self.db.scalars(
            select(BusinessContact).where(
                BusinessContact.business_id == business.id,
                BusinessContact.type == ContactType.EMAIL,
                BusinessContact.verification_status.in_([VerificationStatus.DISCOVERED, VerificationStatus.UNKNOWN]),
            )
        )
        cache = self.__dict__.setdefault("_mx_cache", {})
        for contact in emails:
            local, at, domain = contact.normalized_value.rpartition("@")
            if not at or not local or not domain:
                continue
            accepts = await domain_accepts_mail(domain, cache)
            if accepts is False:
                contact.verification_status = VerificationStatus.INVALID
                contact.verified_at = datetime.now(UTC)
                contact.usage_restrictions = f"Domain {domain} has no mail server (DNS MX check)."
            elif accepts:
                contact.confidence = min(contact.confidence + 0.05, 0.95)

    async def _demo_verify(self, business: Business) -> None:
        """DEMO MODE only: fictional verification so the workflow can be demonstrated end to end."""
        emails = await self.db.scalars(
            select(BusinessContact).where(
                BusinessContact.business_id == business.id, BusinessContact.type == ContactType.EMAIL
            )
        )
        for c in emails:
            c.verification_status = (
                VerificationStatus.VERIFIED if c.subtype == "general" else VerificationStatus.UNVERIFIED
            )
            c.verified_at = datetime.now(UTC)
            c.usage_restrictions = "DEMO: fictional verification result."

    async def _refresh_contact_flags(self, business: Business) -> None:
        await self.db.flush()
        rows = (
            await self.db.execute(
                select(BusinessContact.type, BusinessContact.verification_status).where(
                    BusinessContact.business_id == business.id
                )
            )
        ).all()
        business.contact_count = len(rows)
        business.has_verified_contact = any(
            v == VerificationStatus.VERIFIED and t in (ContactType.EMAIL, ContactType.PHONE) for t, v in rows
        )

    async def _evidence_for(self, business: Business) -> list[dict]:
        rows = await self.db.scalars(
            select(BusinessEvidence)
            .where(BusinessEvidence.business_id == business.id)
            .order_by(BusinessEvidence.kind, BusinessEvidence.signal_key)
        )
        evidence = []
        for i, e in enumerate(rows, start=1):
            item = {
                "id": f"E{i}",
                "kind": e.kind,
                "url": e.url,
                "title": e.title,
                "excerpt": (e.excerpt or "")[:1200],
                "observed": e.observed,
            }
            if e.kind == "signal":
                item["signal"] = e.signal_key
                item["label"] = e.title
                item["observed_note"] = "observed" if e.observed else "not observed on inspected pages"
            evidence.append(item)
        return evidence

    async def _analysis_ctx(self) -> dict[str, Any]:
        """AI service, mode, target and seller context: built once per run."""
        if self._an_ctx is not None:
            return self._an_ctx
        creds = {}
        for key in AI_PROVIDERS:
            c, _ = await provider_svc.credentials_for(self.db, self.campaign.workspace_id, key)
            state = await provider_svc.provider_state(self.db, self.campaign.workspace_id, key)
            if state.status.value == "connected":
                creds[key] = c
        ai = AIService(creds)
        mode = "demo" if self.campaign.is_demo else (ai.provider or "heuristic")
        self._set_checkpoint(ai_provider=mode)
        if mode == "heuristic":
            self.partial_reasons.append("AI provider not configured; rule-based analysis used")
            await self.event(
                Stage.AI_ANALYSIS,
                "provider_unavailable",
                "No AI provider configured: using the rule-based analyzer (labelled 'heuristic').",
                level="warning",
                provider_key="anthropic",
                t="no_ai",
            )
        target = {
            "industry": self.campaign.industry,
            "country": self.campaign.country,
            "city": self.campaign.city,
            "keywords": self.campaign.keywords,
            "characteristics": self.campaign.characteristics,
            "services": self.campaign.services,
        }
        profile = await self.db.scalar(
            select(WorkspaceProfile).where(WorkspaceProfile.workspace_id == self.campaign.workspace_id)
        )
        seller = seller_context(profile, list(self.campaign.services or [])) if profile else {}
        self._an_ctx = {"ai": ai, "mode": mode, "target": target, "seller": seller}
        return self._an_ctx

    async def _analyze_one(self, lead: CampaignLead, business: Business) -> None:
        ctx = await self._analysis_ctx()
        ai, mode, target, seller = ctx["ai"], ctx["mode"], ctx["target"], ctx["seller"]
        evidence = await self._evidence_for(business)
        biz = {
            "name": business.name,
            "website": business.website_url,
            "industry": business.industry,
            "city": business.city,
            "country": business.country,
            "description": business.description,
        }
        await self.push_progress(
            activity=f"Analyzing {business.name}", provider=mode, activity_t=("analyzing", {"name": business.name})
        )
        usage = {"provider": mode, "model": None, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
        analysis: BusinessAnalysis
        try:
            if mode in AI_PROVIDERS:
                result = await ai.analyze_business(business=biz, evidence=evidence, target=target, seller=seller)
                analysis = result.output
                usage = {
                    "provider": result.provider,
                    "model": result.model,
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                    "cost_usd": result.cost_usd,
                }
            else:
                analysis = heuristic_analysis(business=biz, evidence=evidence, target=target, seller=seller)
        except (AIUnavailable, AIRefused) as exc:
            lead.processing_error = f"analysis: {exc}"[:500]
            analysis = heuristic_analysis(business=biz, evidence=evidence, target=target, seller=seller)
            usage["provider"] = "heuristic"
            await self.event(
                Stage.AI_ANALYSIS,
                "analysis_fallback",
                f"AI analysis unavailable for {business.name}: {exc}. Rule-based result stored.",
                level="warning",
                t="analysis_fallback",
                p={"name": business.name, "error": str(exc)},
            )
        except Exception as exc:  # provider/network errors: isolate per lead
            lead.processing_error = f"analysis: {type(exc).__name__}: {exc}"[:500]
            lead.analyzed = True
            await self.event(
                Stage.AI_ANALYSIS,
                "lead_failed",
                f"Analysis failed for {business.name}: {exc}",
                level="error",
                t="analysis_failed",
                p={"name": business.name, "error": str(exc)},
            )
            await self.db.commit()
            return
        ev_by_id = {e["id"]: e for e in evidence}
        self.db.add(
            LeadAssessment(
                business_id=business.id,
                campaign_id=self.campaign.id,
                summary=analysis.business_summary,
                observed_signals=[s.model_dump() for s in analysis.observed_signals],
                hypotheses=[h.model_dump() for h in analysis.hypotheses],
                potential_problems=analysis.potential_problems,
                evidence_links=[
                    {"id": i, "url": ev_by_id[i].get("url"), "title": ev_by_id[i].get("title")}
                    for i in sorted({i for s in analysis.observed_signals for i in s.evidence_ids})
                    if i in ev_by_id
                ],
                recommended_services=[r.model_dump() for r in analysis.recommended_services],
                opportunity=analysis.opportunity,
                suggested_pitch=analysis.suggested_pitch,
                unknowns=analysis.unknowns,
                confidence=analysis.confidence,
                industry_fit=analysis.industry_fit,
                characteristics_fit=analysis.characteristics_fit,
                **usage,
            )
        )
        business.recommended_service = (
            analysis.recommended_services[0].service if analysis.recommended_services else None
        )
        business.last_analyzed_at = datetime.now(UTC)
        lead.analyzed = True
        await self.db.commit()

    async def stage_analysis(self) -> None:
        await self.check_control()  # most leads were analysed as they were researched: honour a pause here too
        leads = await self._pending_leads("analyzed")
        mode = (await self._analysis_ctx())["mode"]
        for lead, business in leads:
            await self.check_control()
            await self._analyze_one(lead, business)
        if self.only_business is not None:  # one lead: the campaign's own stage state is untouched
            return
        await self._complete_stage(Stage.AI_ANALYSIS)
        await self.event(
            Stage.AI_ANALYSIS, "stage_done", f"Analysis completed ({mode})", t="analysis_done", p={"mode": mode}
        )
        await self.push_progress(force=True)

    async def _score_one(self, lead: CampaignLead, business: Business) -> None:
        ws_settings = (self.workspace.settings if self.workspace else {}) or {}
        weights = ws_settings.get("scoring_weights")
        thresholds = ws_settings.get("scoring_thresholds")
        min_score = float(self.settings["min_score"])
        assessment = await self.db.scalar(
            select(LeadAssessment)
            .where(LeadAssessment.business_id == business.id)
            .order_by(LeadAssessment.created_at.desc())
            .limit(1)
        )
        contacts = (
            await self.db.scalars(
                select(BusinessContact).where(
                    BusinessContact.business_id == business.id, BusinessContact.is_suppressed.is_(False)
                )
            )
        ).all()
        summary = ContactSummary()
        deciders = {
            c.person_name
            for c in contacts
            if c.type == ContactType.PERSON and c.verification_status == VerificationStatus.VERIFIED
        }
        summary.verified_decision_maker = bool(deciders)
        summary.decision_maker_direct = any(
            c.person_name in deciders
            and c.type in (ContactType.EMAIL, ContactType.PHONE, ContactType.WHATSAPP)
            and c.verification_status != VerificationStatus.INVALID
            for c in contacts
        )
        for c in contacts:
            if c.verification_status == VerificationStatus.INVALID:
                continue
            if (
                c.type in (ContactType.EMAIL, ContactType.PHONE)
                and c.verification_status == VerificationStatus.VERIFIED
            ):
                summary.verified_direct += 1
            elif c.type == ContactType.EMAIL and c.subtype not in ("individual",):
                summary.discovered_role_email += 1
            elif c.type in (ContactType.PHONE, ContactType.WHATSAPP):
                summary.discovered_phone_or_whatsapp += 1
            elif c.type in (ContactType.CONTACT_PAGE, ContactType.SOCIAL):
                summary.indirect_only += 1
        ev = (
            await self.db.execute(
                select(BusinessEvidence.kind, BusinessEvidence.signal_key, BusinessEvidence.observed).where(
                    BusinessEvidence.business_id == business.id
                )
            )
        ).all()
        pages = sum(1 for k, _, _ in ev if k == "page")
        signals = sum(1 for k, key, o in ev if k == "signal" and o and key not in BASELINE_SIGNALS)
        external = sum(1 for k, _, o in ev if k in EXTERNAL_EVIDENCE_KINDS and o)
        recommended = [r["service"] for r in (assessment.recommended_services if assessment else [])]
        result = score_lead(
            ScoringInput(
                industry_matches_target=(business.industry == self.campaign.industry),
                ai_industry_fit=assessment.industry_fit if assessment else None,
                recommended_services=recommended,
                wanted_services=list(self.campaign.services or []),
                contacts=summary,
                observed_signal_count=signals,
                pages_inspected=pages,
                assessment_confidence=assessment.confidence if assessment else None,
                characteristics_fit=assessment.characteristics_fit if assessment else None,
                has_target_characteristics=bool(self.campaign.characteristics),
                last_enriched_at=business.last_enriched_at,
                website_reachable=pages > 0,
                external_observations=external,
            ),
            weights,
            thresholds,
        )
        self.db.add(
            LeadScore(
                business_id=business.id,
                campaign_id=self.campaign.id,
                assessment_id=assessment.id if assessment else None,
                total=result.total,
                priority=result.priority,
                factors=result.factors,
                weights=result.weights,
                explanation=result.explanation,
                scoring_version=result.version,
            )
        )
        lead.score = result.total
        lead.priority = result.priority
        was_qualified = bool(lead.qualified)
        lead.qualified = result.total >= min_score and result.priority != Priority.NEEDS_REVIEW
        lead.scored = True
        business.latest_score = result.total
        business.latest_priority = result.priority
        if lead.qualified and not was_qualified and lead.delivery == dlv.DELIVERED:
            # A re-analysed delivered lead; new leads are announced when delivered (delivery.deliver).
            await webhook_svc.lead_qualified(self.db, business)
        await self.db.commit()
        await self.push_progress(
            activity=f"Scored {business.name}: {result.total}",
            activity_t=("scored", {"name": business.name, "score": result.total}),
        )

    async def _finish_lead(self, lead: CampaignLead, business: Business) -> None:
        """Analyse and score one researched, reachable lead; deliver it at once if it passes the quality bar.

        Leads below the bar stay READY (reserve): not shown, not charged. The end of the run tops up
        any shortfall from the best of them (stage_delivery).
        """
        if self.settings.get("ai_analysis", True) and not lead.analyzed:
            await self._analyze_one(lead, business)
        if not lead.scored:
            await self._score_one(lead, business)
        if not lead.qualified or lead.delivery != dlv.READY or await self._outstanding() <= 0:
            return
        _, out_of_credits = await dlv.deliver_lead(self.db, self.campaign, lead.id)
        if out_of_credits:
            raise StopRun("Credits exhausted", CampaignStatus.PARTIALLY_COMPLETED, "credits_exhausted")
        await self._note_first_ready()
        await self.push_progress(force=True)

    async def stage_scoring(self) -> None:
        await self.check_control()
        leads = await self._pending_leads("scored")
        for lead, business in leads:
            await self.check_control()
            await self._score_one(lead, business)
        if self.only_business is not None:
            return
        await self.stage_delivery()
        await self._complete_stage(Stage.LEAD_SCORING)
        stats = await self.compute_stats()
        await self.event(
            Stage.LEAD_SCORING,
            "stage_done",
            f"Scoring completed: {stats['qualified']} qualified of {stats['unique_leads']} (target {stats['target']})",
            t="scoring_done",
            p={"qualified": stats["qualified"], "total": stats["unique_leads"], "target": stats["target"]},
        )

    async def stage_delivery(self) -> None:
        """Hand the client what is owed: the best READY leads by final score, charged one by one."""
        owed = await self._outstanding()
        _, out_of_credits = await dlv.deliver(self.db, self.campaign, owed)
        if out_of_credits:
            raise StopRun("Credits exhausted", CampaignStatus.PARTIALLY_COMPLETED, "credits_exhausted")
        short = await self._outstanding()
        if short:
            target = int(self.settings["target_count"])
            await self.event(
                Stage.LEAD_SCORING,
                "fewer_found",
                f"{target - short} of the {target} requested leads found; no more matching businesses were reachable",
                t="fewer_found",
                p={"found": target - short, "target": target},
            )


async def start_new_run(db: AsyncSession, campaign: Campaign, celery_task_id: str | None = None) -> CampaignRun:
    last = await db.scalar(select(func.max(CampaignRun.run_number)).where(CampaignRun.campaign_id == campaign.id))
    run = CampaignRun(
        campaign_id=campaign.id,
        run_number=(last or 0) + 1,
        status=CampaignStatus.QUEUED,
        checkpoint={},
        counters={},
        celery_task_id=celery_task_id,
    )
    db.add(run)
    await db.flush()
    return run


async def execute_campaign(
    db: AsyncSession,
    campaign_id: uuid.UUID,
    run_id: uuid.UUID,
    site_transport: httpx.AsyncBaseTransport | None = None,
    page_source: PageSource | None = None,
    search_transport: httpx.AsyncBaseTransport | None = None,
    finder_transport: httpx.AsyncBaseTransport | None = None,
    council_transport: httpx.AsyncBaseTransport | None = None,
) -> CampaignStatus | None:
    """Entry point used by the Celery worker (and tests). Idempotent: finished runs are not re-executed."""
    campaign = await db.get(Campaign, campaign_id)
    run = await db.get(CampaignRun, run_id)
    if campaign is None or run is None or campaign.deleted_at is not None:
        return None
    if run.finished_at is not None:
        return CampaignStatus(run.status)
    if campaign.status in (CampaignStatus.PAUSED, CampaignStatus.CANCELLED):
        return CampaignStatus(campaign.status)
    await db.refresh(campaign, attribute_names=["sources"])
    pipeline = CampaignPipeline(
        db,
        campaign,
        run,
        site_transport=site_transport,
        page_source=page_source,
        search_transport=search_transport,
        finder_transport=finder_transport,
        council_transport=council_transport,
    )
    status = await pipeline.execute()
    if status in (CampaignStatus.COMPLETED, CampaignStatus.PARTIALLY_COMPLETED, CampaignStatus.FAILED):
        from app.services.notifications import notify_campaign_finished
        from app.services.notify.events import campaign_finished

        try:
            await notify_campaign_finished(db, campaign)
        except Exception:  # noqa: BLE001 - notification failure must not change campaign outcome
            log.exception("completion notification failed")
        try:
            await campaign_finished(db, campaign)  # bell / email / Telegram per the user's notification settings
            await db.commit()
        except Exception:  # noqa: BLE001
            log.exception("queueing completion notifications failed")
        try:
            await webhook_svc.campaign_finished(db, campaign, run.id)  # own endpoints only, once per run
            await db.commit()
        except Exception:  # noqa: BLE001 - an integration must not change the campaign outcome
            await db.rollback()
            log.exception("queueing the campaign.finished webhook failed")
    return status
