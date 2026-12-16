"""Truecaller caller ID on decision makers' numbers (app/research/enrichment/truecaller.py)."""

import pytest

from app.research.enrichment import truecaller
from app.research.enrichment.decision_makers import DecisionMaker
from app.research.providers.base import ProviderContext, ProviderError, RateLimited

OWNER_MOBILE = "+966501112233"
FRONT_DESK = "+966502223344"


def _ctx(usage: list) -> ProviderContext:
    async def record(*args):
        usage.append(args)

    return ProviderContext(credentials={"installation_id": "iid"}, settings={}, record_usage=record)


def _answer(name: str | None, *, email: str | None = None, spam: int = 0) -> dict:
    row = {"name": name, "phones": [{"numberType": "MOBILE", "carrier": "STC"}], "spamInfo": {"spamScore": spam}}
    if email:
        row["internetAddresses"] = [{"id": email, "service": "email"}]
    return {"status_code": 200, "data": {"data": [row]}}


@pytest.fixture
def directory(monkeypatch):
    """number -> Truecaller answer; records what was asked."""
    book: dict[str, dict] = {}
    asked: list[tuple[str, str]] = []

    async def search(number, country, installation_id):
        asked.append((number, installation_id))
        return book.get(number, {"status_code": 200, "data": {"data": []}})

    monkeypatch.setattr(truecaller, "search_phonenumber", search)
    return book, asked


def _owner(**kw) -> DecisionMaker:
    return DecisionMaker("Dr. Omar Khaled", "Owner", "website", "u", "e", 0.5, **kw)


async def test_confirm_vouches_when_the_number_is_registered_to_the_person(directory):
    book, asked = directory
    book[OWNER_MOBILE] = _answer("عمر خالد Omar Khaled", email="omar.k@gmail.com")
    usage: list = []
    dm = _owner(phone=OWNER_MOBILE)
    await truecaller.TruecallerCheck(_ctx(usage)).confirm(dm)
    assert "truecaller" in dm.vouched_by and dm.confidence == 0.75
    assert dm.personal_email == "omar.k@gmail.com" and dm.channel_sources["personal_email"] == "truecaller"
    assert asked == [(OWNER_MOBILE, "iid")] and usage[0][:2] == ("truecaller", "search")


async def test_confirm_does_not_vouch_on_one_shared_name_part(directory):
    book, _ = directory
    book[OWNER_MOBILE] = _answer("Omar Plumbing")
    dm = _owner(phone=OWNER_MOBILE)
    await truecaller.TruecallerCheck(_ctx([])).confirm(dm)
    assert dm.phone == OWNER_MOBILE and "truecaller" not in dm.vouched_by


async def test_confirm_drops_a_spam_number(directory):
    book, _ = directory
    book[OWNER_MOBILE] = _answer("Omar Khaled", spam=9)
    dm = _owner(phone=OWNER_MOBILE)
    dm.channel_sources["phone"] = "lusha"
    await truecaller.TruecallerCheck(_ctx([])).confirm(dm)
    assert dm.phone is None and "phone" not in dm.channel_sources


async def test_claim_gives_the_business_mobile_registered_to_the_owner(directory):
    book, asked = directory
    book[FRONT_DESK] = _answer("Smile Dental Reception")
    book[OWNER_MOBILE] = _answer("Omar Khaled")
    dm = _owner()
    other = DecisionMaker("Sara Ali", "Manager", "website", "u", "e", 0.5)
    lines = ["+966112345678", FRONT_DESK, OWNER_MOBILE]  # a Riyadh landline is never asked about
    assert await truecaller.TruecallerCheck(_ctx([])).claim([dm, other], lines, "SA")
    assert dm.phone == OWNER_MOBILE and dm.channel_sources["phone"] == "truecaller"
    assert other.phone is None
    assert [n for n, _ in asked] == [FRONT_DESK, OWNER_MOBILE]


async def test_claim_caps_lookups_and_asks_each_number_once(directory):
    _, asked = directory
    check = truecaller.TruecallerCheck(_ctx([]))
    lines = ["+966501000001", "+966501000002", "+966501000003"]
    assert not await check.claim([_owner()], lines, "SA", max_lookups=2)
    assert not await check.claim([_owner()], lines, "SA", max_lookups=2)
    assert len(asked) == 2


async def test_daily_cap_stops_lookups(directory):
    _, asked = directory

    async def no_more():
        return False

    with pytest.raises(truecaller.DailyLimitReached):
        await truecaller.TruecallerCheck(_ctx([]), no_more).confirm(_owner(phone=OWNER_MOBILE))
    assert asked == []


@pytest.mark.parametrize(("status", "error"), [(429, RateLimited), (401, ProviderError), (500, ProviderError)])
async def test_account_problems_raise(monkeypatch, status, error):
    async def search(number, country, installation_id):
        return {"status_code": status, "error": "HTTP Error", "message": "x"}

    monkeypatch.setattr(truecaller, "search_phonenumber", search)
    usage: list = []
    with pytest.raises(error):
        await truecaller.lookup(_ctx(usage), OWNER_MOBILE)
    assert usage[0][4] is False
