"""Search query expansion: industry terms x place x keywords, in Arabic and English, for any market."""

from app.research.catalog import city_names, industry_terms, is_arabic, nationwide_cities, place_names
from app.research.providers.base import SearchQuery


def build_search_queries(q: SearchQuery, max_queries: int = 16, with_exclusions: bool = True) -> list[str]:
    """What the customer asked for first (their keywords), then every catalog term for the place, then the same
    terms in the biggest cities when no city was chosen. Campaign language first. Places outside the catalog (any
    governorate or district) are used as typed. `with_exclusions` is off for Google Maps, which is a place search
    and not a text search; the relevance gate applies exclusions to what every source returns."""
    terms_en, terms_ar = industry_terms(q.industry)
    place_en, place_ar = place_names(q.country, q.city, q.region)
    keywords_en = [k for k in q.keywords if not is_arabic(k)]
    keywords_ar = [k for k in q.keywords if is_arabic(k)]
    excluded = " ".join(f"-{_quote(k)}" for k in q.excluded_keywords[:5]) if with_exclusions else ""

    by_lang: dict[str, list[str]] = {"en": [], "ar": []}
    by_lang["en"].extend(f"{kw} in {place_en}" for kw in keywords_en[:4])
    by_lang["ar"].extend(f"{kw} في {place_ar}" for kw in keywords_ar[:4])
    for term in terms_en:
        by_lang["en"].append(f"{term} in {place_en}")
    for term in terms_ar:
        by_lang["ar"].append(f"{term} في {place_ar}")
    if not q.city and not q.region:
        for city in nationwide_cities(q.country):
            by_lang["en"].extend(f"{term} in {city}" for term in terms_en[:1])
            ar_city = city_names(q.country, city)[1] or city
            by_lang["ar"].extend(f"{term} في {ar_city}" for term in terms_ar[:1])
    if not terms_en and not terms_ar:
        lang = "ar" if is_arabic(q.industry) else "en"
        by_lang[lang].append(f"{q.industry} {place_ar if lang == 'ar' else place_en}")

    # Interleave the two languages so a small budget still covers both, campaign language first.
    langs = ["ar", "en"] if q.language == "ar" else ["en", "ar"]
    a, b = by_lang[langs[0]], by_lang[langs[1]]
    queries = [x for pair in zip(a, b, strict=False) for x in pair] + a[len(b) :] + b[len(a) :]
    seen: set[str] = set()
    out: list[str] = []
    for query in queries:
        full = f"{query} {excluded}".strip()
        if full.casefold() not in seen:
            seen.add(full.casefold())
            out.append(full)
    return out[:max_queries]


def _quote(k: str) -> str:
    return f'"{k}"' if " " in k else k
