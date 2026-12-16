"""Truecaller caller ID for decision makers' phone numbers (via the `truecallerpy` package).

Truecaller answers "whose number is this?", never "what is this person's number?", so it is used two ways on
decision makers already verified by the pipeline:

- Confirm: a phone some other source gave the person is looked up; the name Truecaller holds for it must be the
  person's name for Truecaller to vouch. A number Truecaller marks as spam is dropped.
- Claim: the business's own mobile lines (website, Maps, directories) are looked up; a line registered to a
  decision maker by name becomes that person's direct phone, and the email on the same profile is added too.

Truecaller's names come from its users' address books, so only a match on at least two name parts counts.
Lookups use an account installation id (`truecallerpy login`, then `truecallerpy -i -r`); this is not an official
API, so a 401/403 switches the source off for the run and a 429 rests it, the same as the paid finders.
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import phonenumbers
from truecallerpy import search_phonenumber

from app.research.enrichment.decision_makers import DecisionMaker
from app.research.enrichment.normalize import normalize_email, normalize_phone
from app.research.enrichment.social_search import name_tokens
from app.research.providers.base import ProviderContext, ProviderError, RateLimited

log = logging.getLogger(__name__)

SOURCE_URL = "https://www.truecaller.com"
# Truecaller's spamScore runs 0..10ish; numbers reported this often are not a person's direct line.
SPAM_SCORE = 5
MIN_NAME_PARTS = 2


@dataclass
class CallerId:
    number: str
    name: str | None = None
    email: str | None = None
    spam: bool = False
    number_type: str | None = None  # MOBILE / FIXED_LINE / ...
    carrier: str | None = None


def is_mobile(e164: str) -> bool:
    try:
        kind = phonenumbers.number_type(phonenumbers.parse(e164, None))
    except phonenumbers.NumberParseException:
        return False
    return kind in (phonenumbers.PhoneNumberType.MOBILE, phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE)


def same_person(caller_name: str | None, dm: DecisionMaker) -> bool:
    """The name Truecaller holds names this person: at least two of their name parts, in any script form."""
    if not caller_name:
        return False
    mine = name_tokens(dm.bare_name)
    if len(mine) < MIN_NAME_PARTS:
        return False
    theirs = set(name_tokens(caller_name))
    return sum(1 for t in mine if t in theirs) >= MIN_NAME_PARTS


def _parse(number: str, body: dict) -> CallerId | None:
    rows = body.get("data") or []
    if not rows or not isinstance(rows[0], dict):
        return None
    row = rows[0]
    email = None
    for addr in row.get("internetAddresses") or []:
        if isinstance(addr, dict) and addr.get("service") == "email":
            email = normalize_email(addr.get("id") or "")
            if email:
                break
    phone = next((p for p in row.get("phones") or [] if isinstance(p, dict)), {})
    spam_info = row.get("spamInfo") or {}
    score = spam_info.get("spamScore") or 0
    return CallerId(
        number=number,
        name=(row.get("name") or "").strip() or None,
        email=email,
        spam=(isinstance(score, int | float) and score >= SPAM_SCORE) or spam_info.get("spamType") == "SPAM",
        number_type=phone.get("numberType"),
        carrier=phone.get("carrier"),
    )


async def lookup(ctx: ProviderContext, number: str) -> CallerId | None:
    """Who Truecaller says `number` (E.164) belongs to; None when it has no entry. Every call is metered."""
    installation_id = ctx.credentials.get("installation_id", "")
    try:
        result = await search_phonenumber(number, "", installation_id)
    except ValueError as exc:  # a non-JSON answer (outage page) or an unparsable number
        await ctx.record_usage("truecaller", "search", 1, 0.0, False, 0)
        raise ProviderError(f"Truecaller answer unreadable: {str(exc)[:120]}", retryable=True) from exc
    status = result.get("status_code") or 0
    ok = "error" not in result and status < 400
    await ctx.record_usage("truecaller", "search", 1, 0.0, ok, status)
    if status == 429:
        raise RateLimited("Truecaller rate limit reached")
    if status in (401, 403):
        raise ProviderError("Truecaller rejected the installation id (log in again)", status_code=status)
    if not ok:
        if status == 404:
            return None
        raise ProviderError(
            f"Truecaller error {status or result.get('message', '')[:120]}",
            retryable=status >= 500 or not status,
            status_code=status or None,
        )
    return _parse(number, result.get("data") or {})


class DailyLimitReached(Exception):
    """The workspace's Truecaller lookups for today are used up."""


class TruecallerCheck:
    """One run's Truecaller lookups: each number is asked once, however many people or businesses share it.
    `allow` is asked before every new lookup (the daily cap); False stops the run's lookups."""

    def __init__(self, ctx: ProviderContext, allow: Callable[[], Awaitable[bool]] | None = None):
        self.ctx = ctx
        self.allow = allow
        self._seen: dict[str, CallerId | None] = {}

    async def who(self, number: str) -> CallerId | None:
        if number not in self._seen:
            if self.allow is not None and not await self.allow():
                raise DailyLimitReached("Truecaller daily lookup limit reached")
            self._seen[number] = await lookup(self.ctx, number)
        return self._seen[number]

    async def confirm(self, dm: DecisionMaker) -> None:
        """Vouch for the person's phone when Truecaller files it under their name; drop it when it is spam."""
        if not dm.phone:
            return
        caller = await self.who(dm.phone)
        if caller is None:
            return
        if caller.spam:
            log.info("truecaller: spam number dropped", extra={"number_end": dm.phone[-4:]})
            dm.phone = None
            dm.channel_sources.pop("phone", None)
            dm.channel_urls.pop("phone", None)
            return
        if same_person(caller.name, dm):
            _vouch(dm, caller)

    async def claim(
        self, people: list[DecisionMaker], lines: list[str], country: str | None, max_lookups: int = 3
    ) -> bool:
        """Give a business mobile line to the decision maker it is registered to. True when a phone was added.
        At most `max_lookups` lines are asked about per business; landlines are never asked about."""
        wanting = [dm for dm in people if not dm.phone]
        if not wanting:
            return False
        numbers = [n for raw in lines if (n := normalize_phone(raw, country)) and is_mobile(n)]
        added = False
        for number in list(dict.fromkeys(numbers))[:max_lookups]:
            caller = await self.who(number)
            if caller is None or caller.spam:
                continue
            for dm in wanting:
                if not dm.phone and same_person(caller.name, dm):
                    dm.set_channel("phone", number, "truecaller", SOURCE_URL)
                    _vouch(dm, caller)
                    added = True
                    break
            if all(dm.phone for dm in wanting):
                break
        return added


def _vouch(dm: DecisionMaker, caller: CallerId) -> None:
    if caller.email:
        dm.set_channel("email", caller.email, "truecaller", SOURCE_URL)
    if "truecaller" not in dm.sources:
        dm.sources.append("truecaller")
    if "truecaller" not in dm.vouched_by:
        dm.vouched_by.append("truecaller")
    dm.confidence = min(0.9, max(dm.confidence, 0.75))
