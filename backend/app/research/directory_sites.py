"""Every directory the "directories" source reads. Data only: add a row to cover a market or an industry.

backend/scripts/check_directories.py runs the production reader on each row; rerun it before each deploy because
directories change. `checked` is the date of the last pass; an empty one means not proven yet.

Modes:
- walk: the yello/yp engine. Its category pages are read directly, page by page (industry_rules.Rule.slugs), so the
  whole list arrives and not only what a search engine shows. Industries with no category there use search.
- search: `<term> <place> site:<domain>` through Brave, then each listing page is read once.
- browse: any other engine, described by a Browse row: read its category index, keep the categories that match the
  campaign's industry, read their pages, then the business pages they link to. Needs no search key.
- snippet: the site refuses crawlers (a bot check, or robots.txt), which is never evaded, so it is never visited.
  Only the title and description Brave's official API returns for it are used.

Scope: countries and groups are "*" or a tuple; a group entry is an industry group or an exact industry key.
Specific rows come before general ones in campaigns (sites_for), and a free-text industry matches "*" rows only.
"""

from typing import NamedTuple

ALL = "*"


class Browse(NamedTuple):
    """How to walk one directory. `{place}` comes from `places` by country; `{n}` is a page number."""

    index: str  # the category index, or the list itself when `category` is empty
    profile: str  # path of a business's own page
    category: str = ""  # category links on the index
    next_page: str = ""  # added to a list URL for page {n}
    places: dict[str, str] = {}  # noqa: RUF012 - read only
    inline: bool = False  # list pages carry the businesses themselves as schema.org data
    guess: str = ""  # category URL from a slug, for categories the index does not list ({place}, {slug})


class Site(NamedTuple):
    domain: str
    countries: tuple[str, ...] | str = ALL
    groups: tuple[str, ...] | str = ALL
    mode: str = "search"
    checked: str = ""
    browse: Browse | None = None


C = "2026-11-06"

_EXPAT = {
    "SA": "middle-east/saudi-arabia",
    "AE": "middle-east/united-arab-emirates",
    "KW": "middle-east/kuwait",
    "QA": "middle-east/qatar",
    "BH": "middle-east/bahrain",
    "OM": "middle-east/oman",
    "JO": "middle-east/jordan",
    "LB": "middle-east/lebanon",
    "IQ": "middle-east/iraq",
    "PS": "middle-east/palestine",
    "SY": "middle-east/syria",
    "YE": "middle-east/yemen",
    "EG": "africa/egypt",
    "MA": "africa/morocco",
    "DZ": "africa/algeria",
    "TN": "africa/tunisia",
    "LY": "africa/libya",
    "SD": "africa/sudan",
}
_CARGO = {
    "SA": "saudi-arabia",
    "AE": "united-arab-emirates",
    "KW": "kuwait",
    "QA": "qatar",
    "BH": "bahrain",
    "OM": "oman",
    "JO": "jordan",
    "LB": "lebanon",
    "IQ": "iraq",
    "EG": "egypt",
    "MA": "morocco",
    "DZ": "algeria",
    "TN": "tunisia",
    "LY": "libya",
    "SD": "sudan",
    "PS": "palestine",
    "SY": "syria",
    "YE": "yemen",
}
_GOAFRICA = {"MA": "ma/annuaire", "DZ": "dz/annuaire", "TN": "tn/annuaire", "EG": "eg/directory"}

SITES: list[Site] = [
    # Read directly, no search key needed
    Site(
        "expat.com",
        tuple(_EXPAT),
        checked=C,
        mode="browse",
        browse=Browse(
            "https://www.expat.com/en/business/{place}/",
            r"/en/business/\d+_",
            r"/{place}/\d+_[a-z-]+/\d+_[a-z-]+/$",
            places=_EXPAT,
        ),
    ),
    Site(
        "goafricaonline.com",
        tuple(_GOAFRICA),
        checked=C,
        mode="browse",
        browse=Browse(
            "https://www.goafricaonline.com/{place}",
            r"^/[a-z]{2}/\d+-",
            r"/{place}/[a-z-]+$",
            places=_GOAFRICA,
            guess="https://www.goafricaonline.com/{place}/{slug}",
        ),
    ),
    Site(
        "yellowpages-uae.com",
        ("AE",),
        checked=C,
        mode="browse",
        browse=Browse(
            "https://www.yellowpages-uae.com/",
            r"-\d+$",
            r"/uae/[a-z-]+$",
            inline=True,
            guess="https://www.yellowpages-uae.com/uae/{slug}",
        ),
    ),
    Site(
        "eyeofriyadh.com",
        ("SA",),
        checked=C,
        mode="browse",
        browse=Browse(
            "https://www.eyeofriyadh.com/directory/", r"/directory/details/\d+_", r"/directory/category/\d+_"
        ),
    ),
    Site(
        "iraqdirectory.com",
        ("IQ",),
        checked=C,
        mode="browse",
        browse=Browse(
            "https://www.iraqdirectory.com/en/business/iraqicompanies.aspx",
            r"/en/business/\d+/",
            r"/en/iraq/business-category/\d+/",
        ),
    ),
    Site(
        "cargolinked.com",
        tuple(_CARGO),
        ("logistics",),
        "browse",
        C,
        Browse(
            "https://cargolinked.com/directory/country/{place}",
            r"/directory/[a-z0-9-]+-[0-9a-f]{8}$",
            next_page="/page/{n}",
            places=_CARGO,
        ),
    ),
    Site(
        "tabibiraq.com",
        ("IQ",),
        ("health",),
        "browse",
        C,
        Browse(
            "https://www.tabibiraq.com/ar/index?subscription_status=Active&page=1",
            r"^/node/\d+",
            next_page="@page={n}",
        ),
    ),
    Site(
        "unirank.org",
        tuple(_CARGO),
        ("universities",),
        "browse",
        C,
        Browse("https://www.unirank.org/{place}/ranking/", r"/uni/[^/]+/?$", places={c: c.lower() for c in _CARGO}),
    ),
    # Worldwide
    Site("fresha.com", groups=("beauty_fitness",), checked=C),
    Site("hotfrog.com", checked=C),
    # Several markets
    Site("edarabia.com", ("SA", "AE", "KW", "QA", "BH", "OM", "JO", "EG", "LB"), ("education",), checked=C),
    Site("earabicmarket.com", ("PS", "LB", "IQ", "JO", "SY", "YE", "LY", "SD", "EG"), checked=C),
    Site("mymidlist.com", ("AE", "SA", "QA", "KW", "OM", "BH"), checked=C),  # does not separate its countries
    # Yello/yp engine (robots.txt asks for 10-40 seconds between pages, which the reader honours)
    Site("qataryello.com", ("QA",), mode="walk", checked=C),
    Site("kuwaityello.com", ("KW",), mode="walk", checked=C),
    Site("bahrainyellow.com", ("BH",), mode="walk", checked=C),
    Site("omanyp.com", ("OM",), mode="walk", checked=C),
    Site("jordanyp.com", ("JO",), mode="walk", checked=C),
    Site("yelleb.com", ("LB",), mode="walk", checked=C),
    Site("egyptyello.com", ("EG",), mode="walk", checked=C),
    Site("algeriayp.com", ("DZ",), mode="walk", checked=C),
    Site("sudanyp.com", ("SD",), mode="walk", checked=C),
    Site("tunisiayp.com", ("TN",), mode="walk", checked=C),
    Site("syriayp.com", ("SY",), mode="walk", checked=C),
    Site("yemenyp.com", ("YE",), mode="walk", checked=C),
    # Refuses crawlers (bot check, or robots.txt for vezeeta): never visited, Brave's own results only.
    Site("saudiayp.com", ("SA",), mode="snippet", checked=C),
    Site("yellowpages.com.eg", ("EG",), mode="snippet", checked=C),
    Site("kerix.net", ("MA",), mode="snippet", checked=C),
    Site("vezeeta.com", ("EG", "SA", "JO", "LB"), ("health",), "snippet", C),
    Site("hatla2ee.com", ("EG", "SA", "AE", "KW", "QA", "OM", "BH", "JO", "LB"), ("auto",), "snippet", C),
    Site("contactcars.com", ("EG",), ("auto",), "snippet", C),
    Site("bayut.sa", ("SA",), ("property",), "snippet", C),
    Site("bayut.com", ("AE",), ("property",), "snippet", C),
    # One market
    Site("elmenus.com", ("EG",), ("food",), checked=C),
    Site("aqarmap.com.eg", ("EG",), ("property",), "snippet", C),
    Site("propertyfinder.eg", ("EG",), ("property",), checked=C),
    Site("propertyfinder.sa", ("SA",), ("property",), checked=C),
    Site("propertyfinder.ae", ("AE",), ("property",), checked=C),
    Site("propertyfinder.qa", ("QA",), ("property",), checked=C),
    Site("propertyfinder.bh", ("BH",), ("property",), checked=C),
    Site("mdares.ai", ("SA",), ("schools", "education", "nurseries"), checked=C),
    Site("telecontact.ma", ("MA",), checked=C),
    Site("yellowpages.ly", ("LY",), checked=C),
]


def extra_rows(spec: str) -> list[Site]:
    """Rows from the DIRECTORY_SITES setting: "EG:education:example.com;SA:*:other.sa"."""
    rows = []
    for item in (spec or "").split(";"):
        parts = [p.strip() for p in item.split(":")]
        if len(parts) == 3 and all(parts):
            country, group = parts[0].upper(), parts[1]
            rows.append(
                Site(parts[2].lower(), ALL if country == ALL else (country,), ALL if group == ALL else (group,))
            )
    return rows


def _rank(site: Site) -> int:
    """Specialist directories first, then the market's general ones, then worldwide ones."""
    return (0 if site.groups != ALL else 2) + (0 if site.countries != ALL else 1)


def sites_for(country: str, industry: str | None, group: str | None, extra: str = "") -> list[Site]:
    cc = country.upper()
    out: dict[str, Site] = {}
    for site in sorted([*SITES, *extra_rows(extra)], key=_rank):
        if site.countries != ALL and cc not in site.countries:
            continue
        if site.groups == ALL or group in site.groups or industry in site.groups:
            out.setdefault(site.domain, site)
    return list(out.values())


def all_domains() -> set[str]:
    return {site.domain for site in SITES}
