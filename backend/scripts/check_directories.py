"""Does each directory really deliver businesses? Runs the production reader on a sample search per market.

    python scripts/check_directories.py            # every row
    python scripts/check_directories.py SA QA      # rows of these markets
    python scripts/check_directories.py --coverage # market x industry group table, no network
    python scripts/check_directories.py --crawl    # no search key: pages reached from each home page

    python scripts/check_directories.py --search   # only the rows that use a search key

Searching needs SERPER_API_KEY or BRAVE_API_KEY.
A row passes when it returns at least one business with a phone, email or website.
Rerun before each deploy: directories change, and the registry must only list ones that work.
"""

import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from urllib.parse import urljoin, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from selectolax.lexbor import LexborHTMLParser as HTMLParser  # noqa: E402

from app.core.safe_http import RobotsDisallowed, SafeFetcher  # noqa: E402
from app.research import serper  # noqa: E402
from app.research.catalog import COUNTRIES, INDUSTRIES, INDUSTRY_GROUPS, directory_rows  # noqa: E402
from app.research.directory_sites import ALL, SITES, Site  # noqa: E402
from app.research.enrichment.normalize import normalize_domain  # noqa: E402
from app.research.providers.base import ProviderContext, ProviderError, SearchQuery  # noqa: E402
from app.research.providers.directories import (  # noqa: E402
    _BLOCK_MARKERS,
    DirectoryProvider,
    profile_links,
)

# A common industry per group, and for "*" rows a mix, since a directory may be strong in one trade only.
SAMPLE = {g: next(k for k, v in INDUSTRIES.items() if v["group"] == g and not v.get("hidden")) for g in INDUSTRY_GROUPS}
GENERAL = ["restaurants", "construction", "medical_clinics"]
WITHOUT_SEARCH = ("walk", "browse")
SEARCH_ONLY = "--search" in sys.argv  # rows that need a search key; the others have --crawl and take minutes each


class OneSite(DirectoryProvider):
    def __init__(self, site: Site) -> None:
        super().__init__(pause=1.0)
        self.only = site

    def _sites(self, query: SearchQuery) -> list[Site]:
        return [self.only]

    def queries(self, query: SearchQuery) -> list[tuple[str, str]]:
        return [p for p in super().queries(query) if p[1]]


async def record(*_: object, **__: object) -> None:
    return None


async def check(site: Site, country: str, industry: str, key: str) -> dict:
    query = SearchQuery(country=country, industry=industry, limit=15, language="ar")
    ctx = ProviderContext(credentials={"api_key": key}, settings={"max_pages": 12}, record_usage=record)
    row = {"site": site.domain, "mode": site.mode, "country": country, "industry": industry}
    try:
        found = await OneSite(site).search_businesses(query, ctx)
    except ProviderError as exc:
        return row | {"found": 0, "reachable": 0, "error": str(exc)[:100]}
    usable = [c for c in found if c.phone or c.email or c.website_url]
    return row | {"found": len(found), "reachable": len(usable), "sample": [c.name for c in usable[:2]]}


async def crawl(site: Site) -> dict:
    """No search key needed: follow links from the home page and run the production parser on what they open."""
    query = SearchQuery(country=site.countries[0] if site.countries != ALL else "AE", industry="restaurants", limit=15)
    provider = DirectoryProvider()
    home = f"https://www.{site.domain}/"
    row = {"site": site.domain, "pages": 0, "found": 0, "reachable": 0, "status": None, "sample": []}
    async with SafeFetcher() as fetcher:
        try:
            page = await fetcher.get(home)
            row["status"] = page.status_code
        except RobotsDisallowed:
            return row | {"status": "robots"}
        except Exception as exc:  # noqa: BLE001 - a report line, not a failure of the tool
            return row | {"status": type(exc).__name__}
        if page.status_code in (403, 429) or _BLOCK_MARKERS.search(page.text[:5000]):
            return row | {"status": f"blocked {page.status_code}"}
        queue, seen = [page.url], {page.url}
        while queue and row["pages"] < 14:
            url = queue.pop(0)
            row["pages"] += 1
            try:
                page = await fetcher.get(url)
            except Exception:  # noqa: BLE001, S112
                continue
            if page.status_code >= 400 or "html" not in page.content_type:
                continue
            for cand in provider.parse_listing(page.text, page.url, site.domain, query):
                row["found"] += 1
                if cand.phone or cand.email or cand.website_url:
                    row["reachable"] += 1
                    row["sample"] = [*row["sample"], cand.name][:2]
            profiles = profile_links(page.text, page.url, site.domain)
            inner = [
                urljoin(page.url, a.attributes.get("href") or "").split("#")[0]
                for a in HTMLParser(page.text).css("a[href]")
            ]
            inner = [u for u in inner if normalize_domain(u) == site.domain and urlparse(u).path.strip("/")]
            fresh = [u for u in [*profiles, *inner[:15]] if u not in seen]
            seen.update(fresh)
            queue = [*[u for u in fresh if u in profiles], *queue, *[u for u in fresh if u not in profiles]]
            await asyncio.sleep(0.7)
    return row


def coverage() -> None:
    print("market".ljust(8) + " ".join(g[:7].ljust(7) for g in INDUSTRY_GROUPS))
    for cc in COUNTRIES:
        cells = [str(len(directory_rows(cc, SAMPLE[g], g))).ljust(7) for g in INDUSTRY_GROUPS]
        print(cc.ljust(8) + " ".join(cells))


async def main(markets: set[str]) -> None:
    key = serper.search_key(os.environ.get("BRAVE_API_KEY", "").strip())
    if not key:
        sys.exit("Set SERPER_API_KEY or BRAVE_API_KEY")
    results = []
    gate = asyncio.Semaphore(6)

    async def row(site: Site, country: str) -> dict:
        samples = GENERAL if site.groups == ALL else [SAMPLE.get(g, g) for g in site.groups][:1]
        best: dict = {}
        async with gate:
            for industry in samples:
                found = await check(site, country, industry, key)
                if found["reachable"] >= best.get("reachable", -1):
                    best = found
                if found["reachable"]:
                    break
        print(json.dumps(best, ensure_ascii=False), flush=True)
        return best

    jobs = []
    for site in SITES:
        codes = list(COUNTRIES) if site.countries == ALL else list(site.countries)
        codes = [c for c in codes if not markets or c in markets]
        if site.countries == ALL:
            codes = codes[:3]
        jobs += [row(site, country) for country in codes if site.mode not in WITHOUT_SEARCH or not SEARCH_ONLY]
    results = await asyncio.gather(*jobs)
    bad = sorted({r["site"] for r in results} - {r["site"] for r in results if r["reachable"]})
    print(f"\n{len(results)} checks; no usable business from: {', '.join(bad) or 'none'}")


async def crawl_all() -> None:
    gate = asyncio.Semaphore(8)

    async def one(site: Site) -> None:
        async with gate:
            print(json.dumps(await crawl(site), ensure_ascii=False), flush=True)

    await asyncio.gather(*(one(s) for s in SITES if s.mode == "search"))


if __name__ == "__main__":
    logging.disable(logging.INFO)
    args = sys.argv[1:]
    if "--coverage" in args:
        coverage()
    elif "--crawl" in args:
        asyncio.run(crawl_all())
    else:
        asyncio.run(main({a.upper() for a in args if not a.startswith("-")}))
