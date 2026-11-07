"""What counts as a match, and which directories each market and industry gets."""

import httpx
import pytest

from app.research.analysis.ai_service import AIResult
from app.research.analysis.heuristic import rule_based_spec
from app.research.catalog import COUNTRIES, INDUSTRIES, INDUSTRY_GROUPS, INDUSTRY_RULES, directory_rows
from app.research.directory_sites import SITES, sites_for
from app.research.enrichment.normalize import business_domain, normalize_domain
from app.research.enrichment.relevance import (
    excluded_hit,
    judge_industry,
    judge_site,
    rule_verdict,
    target_brief,
)
from app.research.enrichment.social_search import SearchHit
from app.research.providers.base import BusinessCandidate, ProviderContext, ProviderError, SearchQuery
from app.research.providers.directories import DirectoryProvider, _one_by_one
from app.research.providers.queries import build_search_queries


def cand(name, category=None, provider="google_maps", **extra):
    raw = {"category": category, **extra} if category else extra
    return BusinessCandidate(
        name=name, country="SA", industry="schools", source_provider=provider, source_url="https://x", raw=raw
    )


# ------------------------------------------------------------------------------------------------ the catalog


def test_every_industry_says_what_counts():
    assert set(INDUSTRY_RULES) == set(INDUSTRIES)
    for key, rule in INDUSTRY_RULES.items():
        assert rule.definition and rule.not_this and rule.yes, key
        assert not isinstance(rule.yes, str) and not isinstance(rule.no, str), key


def test_schools_are_not_a_training_center_by_definition():
    assert INDUSTRIES["schools"]["terms_ar"][0] == "مدرسة"
    assert "training center" not in INDUSTRIES["schools"]["terms_en"]
    assert INDUSTRIES["education"].get("hidden")


@pytest.mark.parametrize(
    ("text", "industry"),
    [
        ("مدارس في السعودية", "schools"),
        ("مراكز تدريب في الرياض", "training_centers"),
        ("مدرسة تعليم قيادة في جدة", "driving_schools"),
        ("عيادات اسنان في القاهرة", "dental_clinics"),
        ("مطاعم في الكويت", "restaurants"),
    ],
)
def test_arabic_requests_without_ai(text, industry):
    spec = rule_based_spec(text)
    assert spec["industry"] == industry and spec["industry_matched"] is True


def test_unknown_request_is_flagged_not_silently_clinics():
    assert rule_based_spec("شيء غير مفهوم")["industry_matched"] is False


# -------------------------------------------------------------------------------------------------- the rules


@pytest.mark.parametrize(
    ("name", "category", "verdict"),
    [
        ("Al Noor", "Private school", "match"),
        ("Future Skills", "Training centre", "mismatch"),
        ("Al Noor", "Driving school", "mismatch"),
        ("Al Noor", "Language school", "mismatch"),
        ("Al Noor", "School supply store", "mismatch"),
        ("Little Stars", "Kindergarten", "mismatch"),
        ("روضة الأزهار", None, "mismatch"),
        ("مركز تدريب الريادة", None, "mismatch"),
        ("مدارس النور الأهلية", None, None),
        ("Al Noor", "Business", None),
    ],
)
def test_school_rules(name, category, verdict):
    assert rule_verdict(INDUSTRY_RULES["schools"], [cand(name, category)]) == verdict


def test_a_school_with_a_nursery_in_its_name_goes_to_the_judge():
    assert rule_verdict(INDUSTRY_RULES["schools"], [cand("مدرسة وحضانة النور")]) is None


def test_whole_words_only():
    assert rule_verdict(INDUSTRY_RULES["fitness"], [cand("Nice", "Shopping mall department")]) is None


def test_a_directory_category_is_too_wide_to_decide():
    assert rule_verdict(INDUSTRY_RULES["schools"], [cand("Happy Kids", "Schools", provider="directories")]) is None


def test_customer_exclusions_cover_every_source():
    assert excluded_hit([cand("مركز النور للتدريب")], ["للتدريب"])
    assert not excluded_hit([cand("مدرسة النور")], ["للتدريب"])


def test_brief_uses_the_definition_not_the_search_terms():
    brief = target_brief("schools", "Schools", "مدارس في الرياض", ["مدرسة"], ["معهد"])
    assert "training center" in brief.split("Reject:")[1]
    assert "Also called" not in brief and "مدارس في الرياض" in brief and "معهد" in brief
    assert "multi-service" not in brief
    assert "multi-service" in target_brief("dental_clinics", "Dental Clinics")


def test_free_text_industry_takes_its_rule_from_the_spec():
    brief = target_brief("منحل", "منحل", must_be="A bee farm.", must_not_be=["honey shop"])
    assert "A bee farm." in brief and "honey shop" in brief


# ---------------------------------------------------------------------------------------------------- the judge


class FlakyAI:
    provider = "deepseek"

    def __init__(self, fail_first_batch_times):
        self.left = fail_first_batch_times
        self.calls = 0

    async def structured(self, system, user, schema):
        self.calls += 1
        if self.left:
            self.left -= 1
            raise RuntimeError("boom")
        items = [{"i": i, "verdict": "match"} for i in range(40) if f'"i": {i},' in user]
        return AIResult(schema(items=items), "deepseek", "m", 1, 1, 0.001)


async def test_a_failed_batch_is_retried():
    verdicts, _, failed = await judge_industry(FlakyAI(1), [[cand("A")]], "Target: x", "Riyadh")
    assert verdicts == {0: "match"} and failed == 0


async def test_a_lost_batch_keeps_the_others():
    groups = [[cand(str(i))] for i in range(25)]
    verdicts, _, failed = await judge_industry(FlakyAI(2), groups, "Target: x", "Riyadh")
    assert failed == 20 and sorted(verdicts) == list(range(20, 25))


async def test_a_site_with_nothing_to_read_stays_unproven():
    ai = FlakyAI(0)
    assert await judge_site(ai, "Target: x", "Riyadh", "A", ["", ""]) == ("unsure", 0.0)
    assert ai.calls == 0


async def test_a_site_the_ai_cannot_judge_stays_unproven():
    assert (await judge_site(FlakyAI(9), "Target: x", "Riyadh", "A", ["A school"]))[0] == "unsure"


# -------------------------------------------------------------------------------------------------- the queries


def test_the_customers_words_are_searched_first():
    q = SearchQuery(country="SA", city="Riyadh", industry="schools", language="ar", keywords=["مدارس عالمية"])
    assert build_search_queries(q, max_queries=2)[0] == "مدارس عالمية في الرياض"


def test_a_search_with_no_city_reaches_beyond_the_capital():
    q = SearchQuery(country="SA", industry="schools", language="ar")
    assert any("جدة" in x for x in build_search_queries(q, max_queries=16))


def test_maps_queries_carry_no_exclusions():
    q = SearchQuery(country="SA", city="Riyadh", industry="schools", excluded_keywords=["nursery"])
    assert "-nursery" in build_search_queries(q)[0]
    assert "-nursery" not in build_search_queries(q, with_exclusions=False)[0]


# --------------------------------------------------------------------------------------------- the directories


@pytest.mark.parametrize("country", [*COUNTRIES, "SY", "YE"])
def test_every_market_has_directories_for_every_group(country):
    for group in INDUSTRY_GROUPS:
        assert sites_for(country, None, group), (country, group)


def test_every_market_has_a_directory_of_its_own():
    for country in COUNTRIES:
        if country != "PS":  # no directory of its own read successfully yet
            assert [s for s in SITES if s.countries != "*" and country in s.countries], country


def test_the_specialist_comes_first():
    rows = directory_rows("SA", "schools")
    assert rows[0].domain in {"edarabia.com", "mdares.ai"}
    assert rows[-1].domain == "hotfrog.com"


def test_no_directory_counts_as_a_business_website():
    for site in SITES:
        assert normalize_domain(f"https://{site.domain}") == site.domain, site
        assert business_domain(f"https://www.{site.domain}/x") is None, site


def test_extra_rows_from_settings_still_work(monkeypatch):
    from app.core import config

    monkeypatch.setattr(config.get_settings(), "directory_sites", "SA:schools:example.sa")
    assert "example.sa" in [s.domain for s in directory_rows("SA", "schools")]


PROFILE = """<html><head><script type="application/ld+json">{"@type": "LocalBusiness",
"@id": "https://www.qataryello.com/company/1/A_School", "name": "A &amp; B School", "telephone": "+974 44552030",
"url": "https://aschool.qa/", "geo": {"@type": "GeoCoordinates", "latitude": "25.28", "longitude": "51.52"}}
</script></head><body><h1>A School</h1></body></html>"""
LIST = '<html><body><a href="/company/1/A_School">A</a><a href="/category/Schools/2">next</a></body></html>'


def walk_transport(requested):
    def handler(request):
        requested.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        body = PROFILE if "/company/" in request.url.path else LIST
        return httpx.Response(200, text=body, headers={"content-type": "text/html"})

    return httpx.MockTransport(handler)


async def test_walk_reads_category_pages_without_a_search():
    requested: list[str] = []
    provider = DirectoryProvider(site_transport=walk_transport(requested), pause=0)
    row = next(s for s in SITES if s.domain == "qataryello.com")
    provider._sites = lambda query: [row]
    provider.queries = lambda query: []
    q = SearchQuery(country="QA", industry="schools", limit=5)
    ctx = ProviderContext(credentials={"api_key": "k"}, settings={"max_pages": 4})
    found = await provider.search_businesses(q, ctx)
    assert requested[1] == "/category/Schools" and "/company/1/A_School" in requested
    c = found[0]
    assert c.name == "A & B School" and c.website_url == "https://aschool.qa" and c.raw["category"] == "Schools"
    assert c.raw["lat"] == "25.28"
    assert c.identifiers["directory"] == "https://www.qataryello.com/company/1/A_School"


def test_walk_pages_follow_the_engine_url_shape():
    provider = DirectoryProvider()
    row = next(s for s in SITES if s.domain == "qataryello.com")
    pages = provider.category_pages(row, SearchQuery(country="QA", city="Doha", industry="schools"), pages_each=2)
    assert pages == [
        "https://www.qataryello.com/category/Schools/city:Doha",
        "https://www.qataryello.com/category/Schools/2/city:Doha",
    ]


async def test_snippet_directories_are_never_visited(monkeypatch):
    from app.research.providers import directories as module

    async def search(*_, **__):
        return [SearchHit("https://saudiayp.com/company/9/Al_Noor", "مدرسة النور - الرياض", "اتصل 0112345678")]

    def refuse(request):
        raise AssertionError(f"visited {request.url}")

    monkeypatch.setattr(module, "web_search", search)
    provider = DirectoryProvider(site_transport=httpx.MockTransport(refuse), pause=0)
    row = next(s for s in SITES if s.domain == "saudiayp.com")
    provider._sites = lambda query: [row]
    q = SearchQuery(country="SA", industry="schools", limit=5)
    found = await provider.search_businesses(q, ProviderContext(credentials={"api_key": "k"}, settings={}))
    assert [c.name for c in found] == ["مدرسة النور"] and found[0].description


async def test_every_directory_refusing_is_a_failure_not_an_empty_success():
    provider = DirectoryProvider(site_transport=httpx.MockTransport(lambda r: httpx.Response(403)), pause=0)
    row = next(s for s in SITES if s.domain == "qataryello.com")
    provider._sites = lambda query: [row]
    provider.queries = lambda query: []
    q = SearchQuery(country="QA", industry="schools", limit=5)
    with pytest.raises(ProviderError):
        await provider.search_businesses(q, ProviderContext(credentials={"api_key": "k"}, settings={"max_pages": 3}))


def test_a_list_page_does_not_merge_its_businesses():
    html = """<html><head><script type="application/ld+json">[
    {"@type": "School", "name": "One", "telephone": "+97444552030"},
    {"@type": "School", "name": "Two", "telephone": "+97444552031"}]</script></head></html>"""
    q = SearchQuery(country="QA", industry="schools")
    found = DirectoryProvider().parse_listing(html, "https://d.qa/list", "d.qa", q)
    assert len({c.identifiers["directory"] for c in found}) == 2


def test_a_normal_page_with_a_recaptcha_script_is_not_a_block():
    from app.research.providers.directories import _BLOCK_MARKERS

    assert not _BLOCK_MARKERS.search('<title>Clinics</title><script src="/recaptcha/api.js"></script>')
    assert _BLOCK_MARKERS.search("<title>Just a moment...</title>")


def test_a_name_with_brackets_is_not_a_crash():
    assert normalize_domain("Al Noor [Main Branch]") is None


def test_each_directory_gets_a_turn():
    a = [cand("A1", phone="1"), cand("A2", phone="2")]
    b = [cand("B1", phone="3")]
    a[0].phone, a[1].phone, b[0].phone = "1", "2", "3"
    assert [c.name for c in _one_by_one([a, b])] == ["A1", "B1", "A2"]


# --------------------------------------------------------------------------------------------- in a campaign

OVERPASS = {
    "elements": [
        {
            "type": "node",
            "id": 21,
            "lat": 24.70,
            "lon": 46.65,
            "tags": {"name": "Al Noor", "amenity": "school", "phone": "+966 11 234 5671", "website": "noor.sa"},
        },
        {
            "type": "node",
            "id": 22,
            "lat": 24.71,
            "lon": 46.66,
            "tags": {"name": "Blue Door", "amenity": "school", "phone": "+966 11 234 5672", "website": "blue.sa"},
        },
        {
            "type": "node",
            "id": 23,
            "lat": 24.72,
            "lon": 46.67,
            "tags": {"name": "Silent Gate", "amenity": "school", "phone": "+966 11 234 5673"},
        },
        {
            "type": "node",
            "id": 24,
            "lat": 24.73,
            "lon": 46.68,
            "tags": {"name": "مركز تدريب الريادة", "amenity": "school", "phone": "+966 11 234 5674"},
        },
    ]
}
PAGES = {"noor.sa": "مدرسة النور للبنات", "blue.sa": "دورات تدريبية للموظفين"}


class SiteJudge:
    """Undecided from the listing; on the website, a school page matches and anything else does not."""

    provider = "deepseek"
    available = True

    async def structured(self, system, user, schema):
        ids = [i for i in range(40) if f'"i": {i},' in user]
        on_site = "<candidates>" in user and ("مدرسة النور" in user or "دورات" in user)
        verdict = ("match" if "مدرسة النور" in user else "mismatch") if on_site else "unsure"
        return AIResult(schema(items=[{"i": i, "verdict": verdict} for i in ids]), "deepseek", "m", 1, 1, 0.0)


async def test_undecided_businesses_are_settled_by_their_site_before_any_charge(client, dispatched, db, monkeypatch):
    import uuid

    from sqlalchemy import select

    from app.core import safe_http
    from app.core.db import get_sessionmaker
    from app.models import Business, CampaignLead, CampaignRun, CreditTransaction
    from app.research import geo
    from app.research.pipeline import CampaignPipeline, execute_campaign
    from app.research.providers.registry import get_discovery_provider

    async def no_dns(self, url):
        return url

    async def riyadh(country, city=None, region=None, transport=None):
        box = geo._freeze([[[[46.4, 24.4], [47.0, 24.4], [47.0, 25.0], [46.4, 25.0], [46.4, 24.4]]]])[0]
        return geo.Place("SA", "Riyadh", 24.7, 46.7, "Asia/Riyadh", True, kind="city", polygons=(box,))

    async def judge(self):
        return SiteJudge()

    def osm(request):
        if "nominatim" in request.url.host:
            hit = {"osm_type": "relation", "osm_id": 1, "lat": "24.7", "lon": "46.7", "name": "Riyadh"}
            return httpx.Response(200, json=[hit])
        return httpx.Response(200, json=OVERPASS)

    def site(request):
        text = PAGES.get(request.url.host)
        if text and request.url.path == "/":
            return httpx.Response(200, text=f"<html><title>{text}</title><body>{text}</body></html>",
                                  headers={"content-type": "text/html"})
        return httpx.Response(404)

    monkeypatch.setattr(safe_http.SafeFetcher, "_check", no_dns)
    monkeypatch.setattr("app.research.pipeline.geo.locate", riyadh)
    monkeypatch.setattr(CampaignPipeline, "_people_ai", judge)
    provider = get_discovery_provider("osm")
    monkeypatch.setattr(provider, "_transport", httpx.MockTransport(osm))
    monkeypatch.setattr(provider, "_pause", 0)
    body = {
        "name": "Riyadh schools",
        "country": "SA",
        "city": "Riyadh",
        "industry": "schools",
        "sources": [{"provider_key": "osm"}],
        "settings": {"target_count": 10, "max_companies": 10, "min_score": 0, "ai_analysis": False},
        "start": True,
    }
    r = await client.post("/api/v1/campaigns", json=body)
    assert r.status_code == 201, r.text
    cid = uuid.UUID(r.json()["id"])
    async with get_sessionmaker()() as s:
        run = await s.scalar(select(CampaignRun).where(CampaignRun.campaign_id == cid))
        await execute_campaign(s, cid, run.id, site_transport=httpx.MockTransport(site))
    names = set(
        await db.scalars(
            select(Business.name)
            .join(CampaignLead, CampaignLead.business_id == Business.id)
            .where(CampaignLead.campaign_id == cid)
        )
    )
    assert names == {"Al Noor"}
    gone = await db.scalar(select(Business).where(Business.name == "Blue Door"))
    assert gone.deleted_at is not None
    charges = (await db.scalars(select(CreditTransaction).where(CreditTransaction.campaign_id == cid))).all()
    assert len(charges) <= 1


# ------------------------------------------------------------------------------------------- browse directories


INDEX = """<html><body><a href="/uae/restaurants">Restaurants</a><a href="/uae/clinics">Clinics</a>
<a href="/uae/advertising-agencies">Advertising</a></body></html>"""
LISTED = """<html><body><h1>Clinics</h1><a href="tel:800">Hotline</a>
<a href="/al-noor-clinic-167892?p=x">Al Noor</a></body></html>"""
BUSINESS = """<html><head><script type="application/ld+json">{"@type": "LocalBusiness", "name": "Al Noor Clinic",
"telephone": "+97165538106"}</script></head><body><h1>Al Noor Clinic</h1></body></html>"""


def browse_transport(pages):
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        body = pages.get(request.url.path)
        if body is None:
            return httpx.Response(404)
        return httpx.Response(200, text=body, headers={"content-type": "text/html"})

    return httpx.MockTransport(handler)


def browse_provider(pages, domain="yellowpages-uae.com"):
    provider = DirectoryProvider(site_transport=browse_transport(pages), pause=0)
    row = next(s for s in SITES if s.domain == domain)
    provider._sites = lambda query: [row]
    return provider


async def test_browse_needs_no_search_key_and_skips_list_page_headings():
    pages = {"/": INDEX, "/uae/clinics": LISTED, "/al-noor-clinic-167892": BUSINESS}
    q = SearchQuery(country="AE", industry="medical_clinics", limit=5)
    ctx = ProviderContext(credentials={}, settings={"max_pages": 6})
    found = await browse_provider(pages).search_businesses(q, ctx)
    assert [c.name for c in found] == ["Al Noor Clinic"]
    assert found[0].raw["category"] == "Clinics"


async def test_browse_tries_the_expected_address_when_the_index_omits_a_category():
    pages = {"/": INDEX, "/uae/lawyers": LISTED, "/al-noor-clinic-167892": BUSINESS}
    q = SearchQuery(country="AE", industry="legal", limit=5)
    row = next(s for s in SITES if s.domain == "yellowpages-uae.com")
    assert list(await browse_provider(pages)._browse_pages(row, q))


async def test_a_directory_source_works_without_any_search_key():
    assert DirectoryProvider().state(ProviderContext(credentials={}, settings={})).status.value == "connected"


def test_general_words_do_not_pick_a_category():
    from app.research.catalog import category_words

    words = category_words("travel_agencies")
    assert "agence" not in words and "agency" not in words and "travel" in words
    assert "restaurant" in category_words("restaurants")


def test_every_market_can_be_read_without_a_search_key():
    for country in [*COUNTRIES, "SY", "YE"]:
        rows = [s for s in SITES if s.mode in ("walk", "browse") and s.countries != "*" and country in s.countries]
        assert rows, country


def test_browse_page_numbers():
    from app.research.providers.directories import _page_url

    row = next(s for s in SITES if s.domain == "tabibiraq.com")
    assert _page_url(row.browse.index, row.browse, 3).endswith("page=3")
    cargo = next(s for s in SITES if s.domain == "cargolinked.com")
    assert _page_url("https://cargolinked.com/directory/country/egypt", cargo.browse, 2).endswith("/egypt/page/2")


async def test_a_slow_page_gets_a_second_try():
    calls = []

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        calls.append(request.url.path)
        if len(calls) == 1:
            raise httpx.ReadTimeout("slow")
        return httpx.Response(200, text=BUSINESS, headers={"content-type": "text/html"})

    provider = DirectoryProvider(site_transport=httpx.MockTransport(handler), pause=0)
    found = await provider._read_listings(
        {"https://d.ae/profile/al-noor": "d.ae"}, SearchQuery(country="AE", industry="medical_clinics"), 3
    )
    assert [c.name for c in found] == ["Al Noor Clinic"] and len(calls) == 2


def test_a_snippet_title_is_cut_to_the_business_name():
    hit = SearchHit("https://yellowpages.com.eg/ar/profile/x/1", "تليفون وعنوان مطعم الكبرى, المنصورة", "17 ش الصاغة")
    q = SearchQuery(country="EG", industry="restaurants")
    cand = DirectoryProvider()._from_snippet(hit, "yellowpages.com.eg", q)
    assert cand.name == "مطعم الكبرى"
