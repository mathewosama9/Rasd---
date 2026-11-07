"""Serper.dev client: Google results through a third-party API, so this server never contacts Google to search.

SERPER_API_KEY may hold several keys (comma/space/newline separated). The first working key is used until it runs
out, then the next one. When none can answer, SerperUnavailable is raised and the caller goes on to Brave.
"""

import logging
import time

import httpx

from app.core.config import get_settings
from app.research.brave_keys import split_keys

log = logging.getLogger(__name__)

SERPER_URL = "https://google.serper.dev/search"
MAX_NUM = 10  # more than 10 results in one request costs 2 credits
REST_SECONDS = 3600.0
SERPER_ONLY = "serper-only"  # stands in for a Brave key when only Serper is connected

_resting: dict[str, float] = {}  # per process, like brave_keys: a recycled worker finds out with one failed request


class SerperUnavailable(Exception):
    """No Serper key could answer; the caller falls back to Brave."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def _active_keys() -> list[str]:
    now = time.monotonic()
    return [k for k in split_keys(get_settings().serper_api_key) if _resting.get(k, 0) <= now]


def configured() -> bool:
    return bool(split_keys(get_settings().serper_api_key))


def available() -> bool:
    return bool(_active_keys())


def reset() -> None:
    _resting.clear()


def search_key(brave_key: str | None) -> str | None:
    """The key that opens web search for a source: Brave's, or a marker when only Serper is connected."""
    return brave_key or (SERPER_ONLY if configured() else None)


def _key_spent(resp: httpx.Response) -> bool:
    """No credits or a rejected key: it will not fix itself soon, so the next key takes over."""
    return resp.status_code in (401, 402, 403) or (resp.status_code == 400 and "credit" in resp.text.lower())


async def search(
    query: str,
    *,
    gl: str | None = None,
    num: int = MAX_NUM,
    page: int = 1,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict]:
    """One Google search through Serper. Returns Brave-shaped results (url, title, description)."""
    body: dict = {
        "q": query,
        "num": min(num, MAX_NUM),
        "hl": "ar" if any("؀" <= c <= "ۿ" for c in query) else "en",
    }
    if gl and gl.upper() != "ALL":
        body["gl"] = gl.lower()
    if page > 1:
        body["page"] = page
    status: int | None = None
    async with httpx.AsyncClient(timeout=15.0, transport=transport) as client:
        for key in _active_keys():
            try:
                resp = await client.post(SERPER_URL, json=body, headers={"X-API-KEY": key})
            except httpx.HTTPError as exc:
                raise SerperUnavailable(f"Serper request failed: {exc}") from exc
            status = resp.status_code
            if _key_spent(resp):
                _resting[key] = time.monotonic() + REST_SECONDS
                log.warning("serper key spent, moving on", extra={"key_end": key[-4:], "status": status})
                continue
            if status == 429:
                continue
            if status != 200:
                raise SerperUnavailable(f"Serper returned {status}", status)
            try:
                organic = resp.json().get("organic") or []
            except ValueError as exc:
                raise SerperUnavailable("Serper returned invalid JSON", status) from exc
            return [
                {"url": r["link"], "title": r.get("title") or "", "description": r.get("snippet") or ""}
                for r in organic
                if r.get("link")
            ]
    raise SerperUnavailable(f"No Serper key could answer (last status {status})", status)
