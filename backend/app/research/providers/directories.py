"""Discover businesses listed in local/industry directories (Yellow Pages, Vezeeta, property portals, Fresha...).

1. Find listing pages: the category pages of "walk" directories directly, the others with the official Brave Search
   API (`<term> <place> site:<directory>`). "snippet" directories answer crawlers with a bot check, so they are never
   visited: only the title and description Brave returns for them are used.
2. Read each listing page once (robots.txt respected, same SafeFetcher as website research, with a pause) and keep
   the business facts the directory publishes as schema.org data: name, phone, email, own website, address,
   social links. Pages without structured data fall back to the page heading plus tel:/mailto: links when the
   page clearly lists a single business.
A directory that blocks or challenges the crawler is skipped for the rest of the run; nothing is evaded.
Directories are data (directory_sites.py + DIRECTORY_SITES env), so markets/industries are added without code.
The open web is searched too and keeps pages with schema.org business data only. Each directory has its own page
budget and they are read side by side, so the first ones in the list cannot use up the campaign.
"""

import asyncio
import html as html_text
import logging
import re
import unicodedata
from itertools import zip_longest
from urllib.parse import unquote, urljoin, urlparse

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from app.core.config import get_settings
from app.core.safe_http import FetchResult, RobotsDisallowed, SafeFetcher, UnsafeURLError
from app.models.enums import ProviderStatus
from app.research import geo, serper
from app.research.catalog import (
    COUNTRIES,
    INDUSTRIES,
    INDUSTRY_RULES,
    TERMS_FR,
    category_words,
    city_names,
    directory_rows,
    industry_terms,
    place_names,
)
from app.research.directory_sites import Browse, Site
from app.research.enrichment.contacts import EMAIL_RE, find_phones, social_profile_url
from app.research.enrichment.normalize import (
    business_domain,
    homepage_url,
    is_shared_host,
    join_url,
    normalize_domain,
    parse_json,
)
from app.research.enrichment.social_search import SearchBlocked, SearchHit, _fold, web_search
from app.research.providers.base import (
    BusinessCandidate,
    ProviderContext,
    ProviderError,
    ProviderInfo,
    ProviderState,
    SearchQuery,
)

log = logging.getLogger(__name__)

_SKIP_TYPES = {
    "person",
    "website",
    "webpage",
    "breadcrumblist",
    "imageobject",
    "videoobject",
    "searchaction",
    "itemlist",
    "listitem",
    "sitenavigationelement",
    "article",
    "blogposting",
    "faqpage",
    "question",
    "answer",
    "review",
    "aggregaterating",
    "offer",
    "postaladdress",
    "geocoordinates",
    "openinghoursspecification",
    "rating",
    "searchresultspage",
    "collectionpage",
    "place",
    "country",
    "city",
    "contactpoint",
    "thing",
}
# Open-web search (markets without a known directory): general sites whose pages are never one business.
_OPEN_SKIP = {"wikipedia.org", "google.com", "youtube.com", "amazon.com", "reddit.com", "quora.com", "medium.com"}
# A challenge page, not a normal page that merely loads a reCAPTCHA script for its contact form.
_BLOCK_MARKERS = re.compile(
    r"<title>[^<]*(just a moment|attention required|access denied|security check)|cf-chl|are you a robot|"
    r"verify you are human|captcha-delivery",
    re.I,
)
# Path words of a directory's list pages (many businesses) vs. one business's own listing page.
_LIST_PATH = re.compile(
    r"/(category|categories|search|list|lists|keywords?|tags?|related|map-category|browse)(/|$|-)", re.I
)
_PROFILE_PATH = re.compile(
    r"/(profile|company|companies|business|businesses|listing|listings|place|places|biz|doctor|doctors|clinic|"
    r"agency|agent|agents|broker|developer|restaurant|school|salon|venue|provider|store|shop|details|item|fiche|"
    r"societe|entreprise|annonceur|node|annuaire-entreprise|showroom|dealer|dr)s?/[^/?#]+",
    re.I,
)
# Words of a directory's own headings ("Guide to government schools"), never a business name.
_DIRECTORY_WORDS = re.compile(r"\b(directory|guide|listings?|yellow pages)\b|دليل|الصفحات الصفراء", re.I)


def _types(node: dict) -> list[str]:
    t = node.get("@type")
    return [x.lower() for x in (t if isinstance(t, list) else [t]) if isinstance(x, str)]


def business_entities(html: str) -> list[dict]:
    """Every schema.org business entity on the page, including those nested in ItemLists (list pages)."""
    out: list[dict] = []
    for script in HTMLParser(html).css('script[type="application/ld+json"]'):
        try:
            data = parse_json(script.text() or "")
        except ValueError:
            continue
        stack = [data]
        while stack:
            cur = stack.pop()
            if isinstance(cur, list):
                stack.extend(cur)
                continue
            if not isinstance(cur, dict):
                continue
            stack.extend(v for v in cur.values() if isinstance(v, (dict, list)))
            types = _types(cur)
            own = types and (not set(types) <= _SKIP_TYPES or (types == ["place"] and cur.get("telephone")))
            if own and isinstance(cur.get("name"), str) and cur["name"].strip():
                out.append(cur)
    return out


def _first_str(v: object) -> str | None:
    if isinstance(v, str) and v.strip():
        return v.strip()
    if isinstance(v, list):
        return next((x.strip() for x in v if isinstance(x, str) and x.strip()), None)
    return None


def _address(v: object) -> str | None:
    if isinstance(v, str):
        return v.strip()[:500] or None
    if isinstance(v, dict):
        parts = [v.get(k) for k in ("streetAddress", "addressLocality", "addressRegion")]
        return ", ".join(p.strip() for p in parts if isinstance(p, str) and p.strip())[:500] or None
    return None


def _own_site(urls: list[str], directory: str) -> str | None:
    for url in urls:
        if normalize_domain(url) == directory or not url.startswith("http"):
            continue
        if business_domain(url):
            return homepage_url(url)
    return None


def _links(v: object) -> list[str]:
    return [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str)]


def profile_links(
    html: str, page_url: str, site: str, limit: int = 60, profile: re.Pattern | None = None
) -> list[str]:
    """Links from a directory list page to the listed businesses' own pages on the same directory."""
    out: list[str] = []
    for a in HTMLParser(html).css("a[href]"):
        href = join_url(page_url, a.attributes.get("href")).split("#")[0].split("?")[0]
        path = urlparse(href).path
        if normalize_domain(href) != site or (profile is None and _LIST_PATH.search(path)):
            continue
        if (profile or _PROFILE_PATH).search(path) and href not in out:
            out.append(href)
            if len(out) >= limit:
                break
    return out


class DirectoryProvider:
    info = ProviderInfo(
        key="directories",
        name="Local directories",
        kind="discovery",
        description="Business listings on local and industry directories (Yellow Pages, Vezeeta, property portals, "
        "Fresha...), found through the Brave Search API and read once each (robots.txt respected).",
        requires=["api_key"],
    )

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        site_transport: httpx.AsyncBaseTransport | None = None,
        pause: float = 1.0,
    ) -> None:
        self._transport = transport
        self._site_transport = site_transport
        self._pause = pause

    def state(self, ctx: ProviderContext) -> ProviderState:
        """Always usable: directories read directly need no key, a search key only adds the others."""
        if not serper.search_key(ctx.credentials.get("api_key")):
            return ProviderState(ProviderStatus.CONNECTED, "Reading directories directly; no search key connected.")
        return ProviderState(ProviderStatus.CONNECTED)

    def _sites(self, query: SearchQuery) -> list[Site]:
        return directory_rows(query.country, query.industry)[: get_settings().directory_sites_per_campaign]

    def _slugs(self, site: Site, query: SearchQuery) -> tuple[str, ...]:
        rule = INDUSTRY_RULES.get(query.industry)
        return rule.slugs if rule is not None and site.mode == "walk" else ()

    def category_pages(self, site: Site, query: SearchQuery, pages_each: int = 5) -> list[str]:
        """First pages of each matching category of a "walk" directory: `/category/Schools/2/city:Doha`."""
        city = f"/city:{(city_names(query.country, query.city)[0] or '').replace(' ', '_')}" if query.city else ""
        out = []
        for page in range(1, pages_each + 1):
            number = f"/{page}" if page > 1 else ""
            out += [f"https://www.{site.domain}/category/{slug}{number}{city}" for slug in self._slugs(site, query)]
        return out

    def queries(self, query: SearchQuery) -> list[tuple[str, str]]:
        """(search text, directory) pairs; directory "" is the open web. The customer's words come first."""
        sites = [s for s in self._sites(query) if not self._slugs(s, query) and s.browse is None]
        terms_en, terms_ar = industry_terms(query.industry)
        place_en, place_ar = place_names(query.country, query.city, query.region)
        kw = list(query.keywords[:2])
        each = 2 if len(sites) <= 3 else 1  # searches cost money: wide coverage shares them between directories
        terms = [(t, place_ar) for t in (kw + terms_ar)[:each]] + [(t, place_en) for t in (kw + terms_en)[:each]]
        pairs = [(f"{t} {place} site:{site.domain}", site.domain) for site in sites for t, place in terms]
        # Any listing page Brave finds, for trades and places no directory here covers.
        open_terms = [f"{t} {place}" for t, place in terms[:2]]
        open_terms += [f"{t} {place_ar} دليل" for t in terms_ar[:1]]
        open_terms += [f"{t} {place_en} directory" for t in terms_en[:1]]
        return list(dict.fromkeys([*pairs, *((q, "") for q in open_terms)]))

    async def search_businesses(self, query: SearchQuery, ctx: ProviderContext) -> list[BusinessCandidate]:
        key = serper.search_key(ctx.credentials.get("api_key"))
        s = get_settings()
        pairs = self.queries(query) if key else []
        direct = any(self._slugs(site, query) or site.browse for site in self._sites(query))
        if not pairs and not direct:
            raise ProviderError(f"No directory can be read for {query.country} / {query.industry}")
        country = (COUNTRIES.get(query.country.upper()) or {}).get("brave_country", "ALL")
        place = await geo.locate(query.country, query.city, query.region)
        total_budget = int(ctx.settings.get("max_pages", s.directory_pages_per_campaign))
        rows = {site.domain: site for site in self._sites(query)}
        page_budget = max(total_budget // (len(rows) + 1), min(12, total_budget))
        pages: dict[str, dict[str, str]] = {}  # directory ("" = open web) -> listing URL -> domain
        snippets: list[BusinessCandidate] = []
        categories: dict[str, str] = {}  # category page -> the category's name
        for site in rows.values():
            for url in self.category_pages(site, query):
                pages.setdefault(site.domain, {})[url] = site.domain
                categories[url] = url.split("/category/")[1].split("/")[0].replace("_", " ")
        for site in rows.values():
            if site.browse is not None:
                for url, label in (await self._browse_pages(site, query)).items():
                    pages.setdefault(site.domain, {})[url] = site.domain
                    categories[url] = label
        for n, (q, site) in enumerate(pairs):
            if n:
                await asyncio.sleep(self._pause)
            try:
                hits = await web_search(
                    q, brave_key=key, transport=self._transport, country=country, count=20, place=place
                )
            except SearchBlocked as exc:
                await ctx.record_usage(self.info.key, "web_search", 1, 0.0, False, 429)
                if pages or snippets:
                    break
                raise ProviderError(f"Brave Search refused the request: {exc}", status_code=429) from exc
            except httpx.HTTPError as exc:  # one bad query must not end the source
                log.info("brave query failed", extra={"query": q, "error": str(exc)[:200]})
                continue
            await ctx.record_usage(self.info.key, "web_search", 1, s.cost_brave_per_request, True, 200)
            for hit in hits:
                domain = normalize_domain(hit.url)
                if not site:  # open web: never a listed directory, whose own mode decides how it is read
                    if domain and domain not in _OPEN_SKIP and not is_shared_host(domain):
                        pages.setdefault("", {}).setdefault(hit.url.split("#")[0], domain)
                elif domain == site and urlparse(hit.url).path.strip("/"):
                    if rows[site].mode == "snippet":
                        cand = self._from_snippet(hit, site, query)
                        snippets += [cand] if cand else []
                    else:
                        pages.setdefault(site, {}).setdefault(hit.url.split("#")[0], site)

        gate = asyncio.Semaphore(4)
        blocked: set[str] = set()

        async def read(site: str, urls: dict[str, str]) -> list[BusinessCandidate]:
            async with gate:
                spec = rows[site].browse if site in rows else None
                return await self._read_listings(urls, query, page_budget, not site, categories, blocked, spec)

        results = await asyncio.gather(*(read(site, urls) for site, urls in pages.items()))
        batches = [snippets, *results]
        for site, found in zip(pages, results, strict=True):
            await ctx.record_usage(self.info.key, f"site:{site or 'open_web'}"[:60], max(len(found), 1), 0.0, True, 200)
        merged = _one_by_one(batches)
        directories = {s for s in pages if s}
        if not merged and directories and directories <= blocked:
            raise ProviderError("Every directory for this market refused automated reading", status_code=429)
        # More than the limit: the relevance gate decides which of them are really what was asked for.
        return merged[: query.limit * 3]

    async def _browse_pages(self, site: Site, query: SearchQuery, pages_each: int = 3) -> dict[str, str]:
        """{list page: category name} of a "browse" directory for this campaign's industry."""
        spec = site.browse
        place = spec.places.get(query.country.upper(), "")
        index = spec.index.format(place=place)
        if not spec.category:  # the whole list is one country or one trade
            out = {index: ""}
            for n in range(2, pages_each + 1):
                out[_page_url(index, spec, n)] = ""
            return out
        pattern = re.compile(spec.category.format(place=re.escape(place)))
        try:
            async with SafeFetcher(
                transport=self._site_transport, skip_dns_check=self._site_transport is not None
            ) as f:
                page = await _fetch(f, index)
        except (RobotsDisallowed, UnsafeURLError, httpx.HTTPError) as exc:
            log.info("directory index not read", extra={"site": site.domain, "error": str(exc)[:120]})
            return {}
        if page.status_code >= 400:
            return {}
        words = category_words(query.industry, list(query.keywords))
        scored: dict[str, tuple[int, str]] = {}
        for a in HTMLParser(page.text).css("a[href]"):
            url = join_url(page.url, a.attributes.get("href")).split("#")[0]
            if not pattern.search(unquote(urlparse(url).path)):
                continue
            label = a.text(strip=True)
            named = re.findall(r"[a-zà-ÿ]+", unquote(f"{label} {urlparse(url).path}").lower())
            hits = len(words & {w.rstrip("s") for w in named})
            if hits:
                scored[url] = max(scored.get(url, (0, "")), (hits, label))
        best = sorted(scored, key=lambda u: scored[u][0], reverse=True)[:4]
        out = {url: scored[url][1] for url in best}
        if not out and spec.guess:  # the index shows only part of the categories: try the expected address
            out = await self._guess_pages(spec, place, query)
            best = list(out)
        for url in best:
            for n in range(2, pages_each + 1):
                if spec.next_page:
                    out[_page_url(url, spec, n)] = scored[url][1]
        return out

    async def _guess_pages(self, spec: Browse, place: str, query: SearchQuery) -> dict[str, str]:
        """Category addresses built from the industry's own words; only those the directory really has are kept."""
        rule = INDUSTRY_RULES.get(query.industry)
        names = [*(rule.slugs if rule else ()), *TERMS_FR.get(query.industry, ())]
        names += [query.industry] if rule is None else [INDUSTRIES[query.industry]["en"]]
        out: dict[str, str] = {}
        async with SafeFetcher(transport=self._site_transport, skip_dns_check=self._site_transport is not None) as f:
            for name in list(dict.fromkeys(_slug(n) for n in names))[:4]:
                url = spec.guess.format(place=place, slug=name)
                try:
                    page = await f.get(url)
                except (RobotsDisallowed, UnsafeURLError, httpx.HTTPError):
                    continue
                if page.status_code == 200 and profile_links(page.text, page.url, normalize_domain(url) or "",
                                                             profile=re.compile(spec.profile)):
                    out[url] = name.replace("-", " ")
                await asyncio.sleep(self._pause)
        return out

    def _from_snippet(self, hit: SearchHit, site: str, query: SearchQuery) -> BusinessCandidate | None:
        """A business from a search result alone. The directory page itself is not opened (see directory_sites.py)."""
        path = urlparse(hit.url).path
        if _LIST_PATH.search(path) or not _PROFILE_PATH.search(path):
            return None
        title = re.sub(r"^(تليفون وعنوان|رقم وعنوان|معرض سيارات|عيادة)\s+", "", (hit.title or "").strip())
        name = re.split(r"\s+[-|–]\s+|,\s", title)[0].strip()
        if not name or _DIRECTORY_WORDS.search(name):
            return None
        phone = next(iter(find_phones(hit.snippet or "", query.country)), None)
        return self._candidate(name=name, url=hit.url, site=site, query=query, phone=phone, description=hit.snippet)

    async def _read_listings(
        self,
        pages: dict[str, str],
        query: SearchQuery,
        budget: int,
        open_web: bool = False,
        categories: dict[str, str] | None = None,
        blocked: set[str] | None = None,
        spec: Browse | None = None,
    ) -> list[BusinessCandidate]:
        found: dict[str, BusinessCandidate] = {}
        profile = re.compile(spec.profile) if spec else None
        blocked = blocked if blocked is not None else set()
        categories = dict(categories or {})
        excluded = [_fold(k) for k in query.excluded_keywords if k]
        queue = list(pages.items())
        queued = set(pages)
        async with SafeFetcher(transport=self._site_transport, skip_dns_check=self._site_transport is not None) as f:
            i = 0
            while i < len(queue) and i < budget:
                url, site = queue[i]
                i += 1
                if site in blocked:
                    continue
                if i > 1:
                    delay = f.crawl_delay(queue[i - 2][0])
                    if delay:
                        budget = min(budget, max(1, int(get_settings().directory_seconds_per_site / delay)))
                    if i > budget:
                        break
                    await asyncio.sleep(max(self._pause, delay))
                try:
                    page = await _fetch(f, url)
                except RobotsDisallowed:
                    blocked.add(site)
                    log.info("directory disallows crawling", extra={"site": site})
                    continue
                except (UnsafeURLError, httpx.HTTPError) as exc:
                    log.info("directory page skipped", extra={"url": url, "error": str(exc)[:120]})
                    continue
                if page.status_code in (403, 429) or _BLOCK_MARKERS.search(page.text[:5000]):
                    blocked.add(site)  # challenged: stop using this directory for the run
                    continue
                if page.status_code >= 400 or "html" not in page.content_type:
                    continue
                # A "browse" list page is not a business, whatever its heading and hotline look like.
                is_profile = profile is None or bool(profile.search(urlparse(page.url).path))
                listed = not is_profile and spec is not None
                cands = (
                    self.parse_listing(page.text, page.url, site, query, structured_only=open_web or listed)
                    if is_profile or spec.inline
                    else []
                )
                if profile is not None and is_profile:
                    cands = cands[:1]  # further entities on a business's page are its neighbours or the directory
                for cand in cands:
                    if categories.get(url):
                        cand.raw["category"] = categories[url]
                    if open_web and not cand.website_url and business_domain(page.url):
                        cand.website_url = homepage_url(page.url)  # the business's own site describing itself
                    if any(x in _fold(cand.name) for x in excluded):
                        continue
                    key = cand.website_url or cand.phone or f"{site}:{_fold(cand.name)}"
                    found.setdefault(key, cand)
                if not cands and not open_web:
                    # A list page: read the businesses' own listing pages it links to next (same directory only).
                    links = profile_links(page.text, page.url, site, profile=profile)
                    fresh = [link for link in links if link not in queued]
                    queued.update(fresh)
                    queue[i:i] = [(link, site) for link in fresh]
                    categories.update(dict.fromkeys(fresh, categories.get(url)))
                if len(found) >= query.limit:
                    break
        return drop_directory_lines(list(found.values()))[: query.limit]

    def parse_listing(
        self, html: str, url: str, site: str, query: SearchQuery, structured_only: bool = False
    ) -> list[BusinessCandidate]:
        """Businesses on one page. `structured_only` (open-web pages) skips the heading/phone fallback, which
        would read any article with a phone number as a business."""
        out: list[BusinessCandidate] = []
        entities = business_entities(html)
        listed = [e for e in entities if _types(e) != ["organization"]]  # an Organization beside them is the publisher
        for e in (listed or entities)[:30]:
            if _DIRECTORY_WORDS.search(e["name"]) or normalize_domain(e["name"]) == site:
                continue  # the directory describing itself
            links = [*_links(e.get("url")), *_links(e.get("sameAs"))]
            if any(normalize_domain(u) == site and not urlparse(u).path.strip("/") for u in _links(e.get("url"))):
                continue
            socials = [c for link in links if (c := social_profile_url(link))[0]]
            out.append(
                self._candidate(
                    name=e["name"].strip(),
                    url=url,
                    site=site,
                    query=query,
                    phone=_first_str(e.get("telephone")),
                    email=(_first_str(e.get("email")) or "").removeprefix("mailto:") or None,
                    website=_own_site(links, site),
                    address=_address(e.get("address")),
                    description=_first_str(e.get("description")),
                    socials=[canon for _, canon in socials],
                    own_url=_listing_url(e, site),
                    geo=e.get("geo"),
                )
            )
        if out or structured_only:
            return out
        return self._fallback(html, url, site, query)

    def _fallback(self, html: str, url: str, site: str, query: SearchQuery) -> list[BusinessCandidate]:
        """No structured data: accept a single-business page (one h1) with a phone or email link."""
        if _LIST_PATH.search(urlparse(url).path):
            return []
        tree = HTMLParser(html)
        for node in tree.css("header, footer, nav, script, style, noscript"):
            node.decompose()  # the directory's own hotline and email live in its page chrome
        h1s = [h.text(strip=True) for h in tree.css("h1") if h.text(strip=True)]
        if not h1s and _PROFILE_PATH.search(urlparse(url).path):  # a business page that names it in the title only
            title = tree.css_first("title")
            h1s = [re.split(r"\s+[-|–]\s+", title.text(strip=True))[0]] if title and title.text(strip=True) else []
        if len(h1s) != 1 or _DIRECTORY_WORDS.search(h1s[0]):
            return []
        phone = email = website = None
        socials: list[str] = []
        for a in tree.css("a[href]"):
            href = (a.attributes.get("href") or "").strip()
            low = href.lower()
            if low.startswith("tel:") and not phone:
                phone = unquote(href[4:])
            elif low.startswith("mailto:") and not email:
                email = unquote(href[7:].split("?")[0])
            elif href.startswith("http"):
                platform, canon = social_profile_url(href)
                if platform:
                    socials.append(canon)
                elif (
                    not website
                    and normalize_domain(href) != site
                    and business_domain(href)
                    and ("website" in a.text(strip=True).lower() or "الموقع" in a.text(strip=True))
                ):
                    website = homepage_url(urljoin(url, href))
        if not phone:
            body = tree.body.text(separator=" ") if tree.body else ""
            phone = next(iter(find_phones(body, query.country)), None)
            email = email or next(iter(EMAIL_RE.findall(body)), None)
        if not (phone or email or website):
            return []
        return [
            self._candidate(
                name=h1s[0][:300],
                url=url,
                site=site,
                query=query,
                phone=phone,
                email=email,
                website=website,
                socials=socials,
            )
        ]

    def _candidate(
        self,
        *,
        name: str,
        url: str,
        site: str,
        query: SearchQuery,
        phone: str | None = None,
        email: str | None = None,
        website: str | None = None,
        address: str | None = None,
        description: str | None = None,
        socials: list[str] | None = None,
        own_url: str | None = None,
        geo: object = None,
    ) -> BusinessCandidate:
        raw: dict = {"directory": site}
        if isinstance(geo, dict) and geo.get("latitude") and geo.get("longitude"):
            raw |= {"lat": geo["latitude"], "lng": geo["longitude"]}
        # The business's own page when it has one: the businesses of a list page must not share one identity.
        identity = own_url or f"{url}#{_fold(name)}"
        return BusinessCandidate(
            name=re.sub(r"\s+", " ", html_text.unescape(name))[:300],
            website_url=website,
            industry=query.industry,
            country=query.country,
            city=query.city,
            address=address,
            description=(description or "")[:1000] or None,
            phone=re.split(r"[,;/]", phone)[0].strip() if phone else None,  # a listing may show several lines
            email=email,
            source_provider=self.info.key,
            source_url=url,
            source_title=f"{site} listing",
            identifiers={"directory": identity},
            social_urls=list(dict.fromkeys(socials or [])),
            raw=raw,
        )

    async def test_connection(self, ctx: ProviderContext) -> ProviderState:
        return self.state(ctx)


async def _fetch(fetcher: SafeFetcher, url: str) -> FetchResult:
    """One more try after a network failure: small directories are slow, and one page can hold a whole category."""
    try:
        return await fetcher.get(url)
    except httpx.TimeoutException:
        await asyncio.sleep(1)
        return await fetcher.get(url)


def _slug(name: str) -> str:
    """"Écoles privées" -> "ecoles-privees", the shape of a category address."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")


def _page_url(url: str, spec: Browse, n: int) -> str:
    """Page {n} of a list: `@` in next_page replaces that query parameter, anything else is added to the path."""
    if spec.next_page.startswith("@"):
        name = spec.next_page[1:].split("=")[0]
        return re.sub(rf"{name}=\d+", spec.next_page[1:].format(n=n), url)
    return url.rstrip("/") + spec.next_page.format(n=n)


def _listing_url(entity: dict, site: str) -> str | None:
    """The entity's own page on the directory, from schema.org `url` or `@id`."""
    urls = [*_links(entity.get("url")), *_links(entity.get("@id"))]
    return next((u for u in urls if normalize_domain(u) == site and urlparse(u).path.strip("/")), None)


def _one_by_one(batches: list[list[BusinessCandidate]]) -> list[BusinessCandidate]:
    """One from each directory in turn, without repeats, so the campaign cap keeps all of them represented."""
    out: dict[str, BusinessCandidate] = {}
    for row in zip_longest(*batches):
        for cand in row:
            if cand is not None:
                out.setdefault(cand.website_url or cand.phone or f"{cand.source_url}:{_fold(cand.name)}", cand)
    return list(out.values())


def drop_directory_lines(cands: list[BusinessCandidate]) -> list[BusinessCandidate]:
    """A phone or email shown for several different businesses of one directory is the directory's own line
    (hotline, ads desk), not theirs: remove it from all of them."""

    def key(c: BusinessCandidate, value: str) -> tuple[str, str]:
        return normalize_domain(c.source_url) or "", re.sub(r"[^\w@.]", "", value.lower())

    names: dict[tuple[str, str], set[str]] = {}
    for c in cands:
        for value in (c.phone, c.email):
            if value:
                names.setdefault(key(c, value), set()).add(_fold(c.name))
    shared = {k for k, n in names.items() if len(n) >= 2}
    for c in cands:
        if c.phone and key(c, c.phone) in shared:
            c.phone = None
        if c.email and key(c, c.email) in shared:
            c.email = None
    return cands
