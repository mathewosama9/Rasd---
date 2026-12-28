"""When a queued outreach email may leave: the client's office hours, the pause between two emails, and the daily
number a new sender starts with. Pure functions of the time they are given; the queue itself is services/drafts.py.

Public holidays and Ramadan are ignored on purpose (the customer's choice): only the weekly weekend is skipped.
"""

import random
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.research.geo import COUNTRY_GEO

BUSINESS, ANY = "business", "any"  # Workspace.outreach_hours
OPENS, CLOSES = 9, 17  # local hours, closing hour excluded

_FRI_SAT, _SAT_SUN = (4, 5), (5, 6)  # datetime.weekday(): Monday is 0
_SAT_SUN_COUNTRIES = ("AE", "LB", "MA", "TN", "TR")

# Minutes between two emails of one workspace. Eight open hours at about 9 minutes each reach the default limit of 50.
GAP_MINUTES = {BUSINESS: (6, 12), ANY: (8, 20)}

# Emails a day in the first, second and third week after a workspace's first email; then the platform's limit.
RAMP = (10, 20, 30)


def known_country(*candidates: str | None) -> str | None:
    """The first of these countries whose time zone we know (the lead's own, then its campaign's)."""
    return next((c.upper() for c in candidates if c and c.upper() in COUNTRY_GEO), None)


def _local(country: str | None, at: datetime) -> datetime:
    return at.astimezone(ZoneInfo(COUNTRY_GEO[country][0]) if country else UTC)


def _is_weekend(country: str | None, local: datetime) -> bool:
    return local.weekday() in (_SAT_SUN if country is None or country in _SAT_SUN_COUNTRIES else _FRI_SAT)


def is_open(hours: str, country: str | None, at: datetime) -> bool:
    if hours == ANY:
        return True
    local = _local(country, at)
    return OPENS <= local.hour < CLOSES and not _is_weekend(country, local)


def next_open(hours: str, country: str | None, at: datetime) -> datetime:
    """`at` itself when it is inside the hours, otherwise the next opening (UTC)."""
    if is_open(hours, country, at):
        return at
    local = _local(country, at)
    opening = local.replace(hour=OPENS, minute=0, second=0, microsecond=0)
    if local >= opening:
        opening += timedelta(days=1)
    while _is_weekend(country, opening):
        opening += timedelta(days=1)
    return opening.astimezone(UTC)


def random_gap(hours: str) -> timedelta:
    low, high = GAP_MINUTES[hours]
    return timedelta(seconds=random.uniform(low * 60, high * 60))  # noqa: S311 - pacing, not security


def average_gap(hours: str) -> timedelta:
    return timedelta(minutes=sum(GAP_MINUTES[hours]) / 2)


def daily_quota(first_sent: datetime | None, platform_limit: int, at: datetime) -> int:
    """How many queued emails may leave on the day of `at`."""
    week = max((at - first_sent).days, 0) // 7 if first_sent else 0
    return min(RAMP[week], platform_limit) if week < len(RAMP) else platform_limit
