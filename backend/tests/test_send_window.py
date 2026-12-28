"""The outreach queue's clock: office hours per country, weekends, pauses and the gradual daily number."""

from datetime import UTC, datetime, timedelta

import pytest

from app.research.geo import COUNTRY_GEO
from app.services import send_window as w

# 2027-01-04 is a Monday. Riyadh is UTC+3 and Dubai UTC+4, all year.
MONDAY = datetime(2027, 1, 4, tzinfo=UTC)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    """`day` days after that Monday, UTC."""
    return MONDAY + timedelta(days=day, hours=hour, minutes=minute)


@pytest.mark.parametrize(("when", "open_"), [
    (at(0, 5, 59), False), (at(0, 6), True), (at(0, 13, 59), True), (at(0, 14), False),
    (at(4, 8), False), (at(5, 8), False), (at(6, 8), True),  # Friday and Saturday closed, Sunday open
])
def test_riyadh_hours(when, open_):
    assert w.is_open(w.BUSINESS, "SA", when) is open_
    assert w.is_open(w.ANY, "SA", when) is True


def test_dubai_is_closed_on_saturday_and_sunday_and_open_on_friday():
    assert [w.is_open(w.BUSINESS, "AE", at(d, 8)) for d in range(3, 8)] == [True, True, False, False, True]


def test_next_open():
    assert w.next_open(w.BUSINESS, "SA", at(0, 8)) == at(0, 8)
    assert w.next_open(w.BUSINESS, "SA", at(0, 2)) == at(0, 6)
    assert w.next_open(w.BUSINESS, "SA", at(0, 20)) == at(1, 6)
    assert w.next_open(w.BUSINESS, "SA", at(3, 20)) == at(6, 6)  # Thursday evening -> Sunday
    assert w.next_open(w.BUSINESS, "AE", at(4, 20)) == at(7, 5)  # Friday evening -> Monday
    assert w.next_open(w.ANY, "SA", at(4, 20)) == at(4, 20)


def test_every_country_has_a_zone_that_opens():
    for country in COUNTRY_GEO:
        opening = w.next_open(w.BUSINESS, country, at(4, 20))
        assert w.is_open(w.BUSINESS, country, opening)
        assert not w.is_open(w.BUSINESS, country, opening - timedelta(minutes=1))


def test_the_campaigns_country_stands_in_for_an_unknown_one():
    assert w.known_country("ae", "SA") == "AE"
    assert w.known_country(None, "SA") == w.known_country("", "SA") == w.known_country("ZZ", "SA") == "SA"
    assert w.known_country(None, None) is None
    assert w.is_open(w.BUSINESS, None, at(0, 9)) and not w.is_open(w.BUSINESS, None, at(0, 8))


def test_pauses_are_random_within_their_range():
    for hours, (low, high) in {w.BUSINESS: (6, 12), w.ANY: (8, 20)}.items():
        gaps = {w.random_gap(hours) for _ in range(200)}
        assert len(gaps) > 100 and timedelta(minutes=low) <= min(gaps) and max(gaps) <= timedelta(minutes=high)


def test_the_daily_number_grows_week_by_week_up_to_the_platform_limit():
    def quota(days, limit=50):
        return w.daily_quota(MONDAY, limit, MONDAY + timedelta(days=days))

    assert w.daily_quota(None, 50, MONDAY) == 10
    assert [quota(d) for d in (0, 6, 7, 13, 14, 20, 21, 400)] == [10, 10, 20, 20, 30, 30, 50, 50]
    assert [quota(d, limit=15) for d in (0, 7, 21)] == [10, 15, 15]
