"""Serper runs first for every web search; Brave takes over whenever it cannot answer."""

import json

import httpx
import pytest

from app.core.config import get_settings
from app.research import serper
from app.research.enrichment.social_search import SearchBlocked, SearchHit, web_search
from app.research.geo import Place
from app.research.providers.base import ProviderContext, ProviderError, SearchQuery
from app.research.providers.brave import BraveSearchProvider

SERPER_BODY = {"organic": [{"link": "https://www.instagram.com/smile", "title": "Smile", "snippet": "Riyadh"}]}
BRAVE_BODY = {"web": {"results": [{"url": "https://brave.example/", "title": "B", "description": "from brave"}]}}


@pytest.fixture(autouse=True)
def serper_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "serper_api_key", "serper-key")
    serper.reset()
    yield
    serper.reset()


class Fake:
    """Answers Serper with `status` and counts the calls that reach each provider."""

    def __init__(self, status: int = 200, body: dict | None = None, text: str | None = None) -> None:
        self.status, self.body, self.text = status, SERPER_BODY if body is None else body, text
        self.serper: list[dict] = []
        self.brave = 0
        self.headers: list[httpx.Headers] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "google.serper.dev":
            self.serper.append(json.loads(request.content))
            self.headers.append(request.headers)
            if self.text is not None:
                return httpx.Response(self.status, text=self.text)
            return httpx.Response(self.status, json=self.body)
        self.brave += 1
        return httpx.Response(200, json=BRAVE_BODY)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


async def test_serper_answers_and_brave_is_not_called():
    fake = Fake()
    hits = await web_search("clinic", brave_key="b", transport=fake.transport, country="SA", count=20)
    assert hits == [SearchHit("https://www.instagram.com/smile", "Smile", "Riyadh")]
    assert fake.brave == 0
    assert fake.headers[0]["X-API-KEY"] == "serper-key"
    assert fake.serper[0] == {"q": "clinic", "num": 10, "hl": "en", "gl": "sa"}


async def test_arabic_query_and_country_from_place_when_brave_has_no_code():
    fake = Fake()
    place = Place("EG", "Cairo", 30.0, 31.2, "Africa/Cairo", True)
    await web_search("عيادة أسنان", brave_key="b", transport=fake.transport, country="ALL", place=place)
    assert fake.serper[0]["hl"] == "ar"
    assert fake.serper[0]["gl"] == "eg"


@pytest.mark.parametrize("status", [400, 401, 402, 403, 429, 500, 503])
async def test_any_serper_error_falls_back_to_brave(status):
    fake = Fake(status)
    hits = await web_search("x", brave_key="b", transport=fake.transport)
    assert [h.url for h in hits] == ["https://brave.example/"]
    assert fake.brave == 1


async def test_timeout_falls_back_to_brave():
    calls = {"brave": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "google.serper.dev":
            raise httpx.ReadTimeout("slow")
        calls["brave"] += 1
        return httpx.Response(200, json=BRAVE_BODY)

    hits = await web_search("x", brave_key="b", transport=httpx.MockTransport(handler))
    assert len(hits) == 1
    assert calls["brave"] == 1


async def test_invalid_json_falls_back_to_brave():
    fake = Fake(200, text="not json")
    assert len(await web_search("x", brave_key="b", transport=fake.transport)) == 1
    assert fake.brave == 1


async def test_no_credits_rests_serper_so_later_searches_go_straight_to_brave():
    fake = Fake(400, {"message": "Not enough credits"})
    await web_search("one", brave_key="b", transport=fake.transport)
    await web_search("two", brave_key="b", transport=fake.transport)
    assert len(fake.serper) == 1
    assert fake.brave == 2


async def test_rate_limit_does_not_rest_serper():
    fake = Fake(429)
    await web_search("one", brave_key="b", transport=fake.transport)
    await web_search("two", brave_key="b", transport=fake.transport)
    assert len(fake.serper) == 2


async def test_without_a_key_serper_is_never_called(monkeypatch):
    monkeypatch.setattr(get_settings(), "serper_api_key", None)
    fake = Fake()
    await web_search("x", brave_key="b", transport=fake.transport)
    assert fake.serper == []
    assert fake.brave == 1


async def test_serper_only_reports_a_block_when_it_fails():
    fake = Fake(500)
    with pytest.raises(SearchBlocked):
        await web_search("x", brave_key=serper.SERPER_ONLY, transport=fake.transport)
    assert fake.brave == 0


def query() -> SearchQuery:
    return SearchQuery(industry="dental", country="SA", city="Riyadh", keywords=["dentist"], limit=1)


def recorder() -> tuple[list[tuple], object]:
    rows: list[tuple] = []

    async def record(*args) -> None:
        rows.append(args)

    return rows, record


async def test_discovery_uses_serper_and_records_it():
    fake = Fake(body={"organic": [{"link": "https://smile-clinic.example/", "title": "Smile Clinic", "snippet": "x"}]})
    rows, record = recorder()
    ctx = ProviderContext(credentials={"api_key": "b"}, settings={"max_queries": 1}, record_usage=record)
    found = await BraveSearchProvider(transport=fake.transport).search_businesses(query(), ctx)
    assert [c.website_url for c in found] == ["https://smile-clinic.example"]
    assert fake.brave == 0
    assert fake.serper[0]["gl"] == "sa"
    assert rows[0][:2] == ("serper", "web_search")
    assert rows[0][3] == get_settings().cost_serper_per_request


async def test_discovery_falls_back_to_brave_page_by_page():
    fake = Fake(500)
    rows, record = recorder()
    ctx = ProviderContext(credentials={"api_key": "b"}, settings={"max_queries": 1}, record_usage=record)
    found = await BraveSearchProvider(transport=fake.transport).search_businesses(query(), ctx)
    assert [c.website_url for c in found] == ["https://brave.example"]
    assert fake.brave >= 1
    assert ("serper", "web_search", 1, 0.0, False, 500) in rows


async def test_discovery_with_serper_only_fails_clearly():
    ctx = ProviderContext(credentials={}, settings={"max_queries": 1})
    provider = BraveSearchProvider(transport=Fake(500).transport)
    assert provider.state(ctx).detail is None
    with pytest.raises(ProviderError, match="no Brave key"):
        await provider.search_businesses(query(), ctx)


async def test_connection_test_stays_on_brave():
    fake = Fake()
    ctx = ProviderContext(credentials={"api_key": "b"}, settings={})
    await BraveSearchProvider(transport=fake.transport).test_connection(ctx)
    assert fake.serper == []
    assert fake.brave == 1


class Keys:
    """Serper accounts by key: each answers `credits` times, then reports it has none left."""

    def __init__(self, **credits: int) -> None:
        self.credits = credits
        self.used: list[str] = []
        self.brave = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host != "google.serper.dev":
            self.brave += 1
            return httpx.Response(200, json=BRAVE_BODY)
        key = request.headers["X-API-KEY"]
        self.used.append(key)
        if self.credits.get(key, 0) <= 0:
            return httpx.Response(400, json={"message": "Not enough credits"})
        self.credits[key] -= 1
        return httpx.Response(200, json=SERPER_BODY)


async def test_each_key_is_used_until_it_runs_out_then_the_next(monkeypatch):
    monkeypatch.setattr(get_settings(), "serper_api_key", "a, b")
    keys = Keys(a=1, b=2)
    for _ in range(3):
        assert len(await web_search("x", brave_key="k", transport=httpx.MockTransport(keys))) == 1
    assert keys.used == ["a", "a", "b", "b"]
    assert keys.brave == 0


async def test_brave_takes_over_when_every_key_is_spent(monkeypatch):
    monkeypatch.setattr(get_settings(), "serper_api_key", "a,b")
    keys = Keys(a=0, b=0)
    transport = httpx.MockTransport(keys)
    await web_search("one", brave_key="k", transport=transport)
    await web_search("two", brave_key="k", transport=transport)
    assert keys.used == ["a", "b"]
    assert keys.brave == 2
    assert not serper.available()
    assert serper.configured()


async def test_rate_limited_key_hands_this_search_to_the_next_without_resting(monkeypatch):
    monkeypatch.setattr(get_settings(), "serper_api_key", "a,b")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        key = request.headers["X-API-KEY"]
        seen.append(key)
        return httpx.Response(429) if key == "a" else httpx.Response(200, json=SERPER_BODY)

    for _ in range(2):
        await web_search("x", brave_key="k", transport=httpx.MockTransport(handler))
    assert seen == ["a", "b", "a", "b"]


@pytest.mark.parametrize("code", ["SA", "EG", "AE", "OM", "KW", "US", "DE"])
async def test_google_country_follows_the_campaign_on_every_search_path(code, monkeypatch):
    from app.research.geo import country_place

    fake = Fake(body={"organic": [{"link": "https://smile-clinic.example/", "title": "Smile Clinic", "snippet": "x"}]})
    await web_search("clinic", brave_key="b", transport=fake.transport, place=country_place(code))
    await web_search("clinic", brave_key="b", transport=fake.transport, country="ALL", place=country_place(code))
    ctx = ProviderContext(credentials={"api_key": "b"}, settings={"max_queries": 1})
    q = SearchQuery(industry="dental", country=code, keywords=["dentist"], limit=1)
    await BraveSearchProvider(transport=fake.transport).search_businesses(q, ctx)
    assert {body["gl"] for body in fake.serper} == {code.lower()}


async def test_search_key_sets_the_place_when_the_relevance_step_did_not_run(monkeypatch):
    from types import SimpleNamespace

    from app.research.pipeline import CampaignPipeline

    run = SimpleNamespace(_place=None, _brave_key="b", campaign=SimpleNamespace(country="SA", city=None, region=None))
    assert await CampaignPipeline._search_key(run) == "b"
    assert run._place.country == "SA"
