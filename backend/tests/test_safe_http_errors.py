"""Websites send all kinds of broken replies. SafeFetcher's callers catch httpx.HTTPError, UnsafeURLError and
RobotsDisallowed, so nothing else may come out of it."""

import httpx
import pytest

from app.core.safe_http import SafeFetcher, UnsafeURLError, public_addresses, validate_url_shape
from app.research.enrichment.website import research_website
from app.services import webhooks


def _site(request: httpx.Request) -> httpx.Response:
    html = {"content-type": "text/html; charset=utf-8"}
    match request.url.path:
        case "/robots.txt":
            return httpx.Response(404)
        case "/":
            return httpx.Response(200, headers=html, text='<title>Clinic</title><a href="/contact">Contact</a>'
                                                          '<a href="/about">About</a>')
        case "/contact":
            return httpx.Response(200, headers={"content-type": "text/html; charset=utf8mb4"},
                                  content="<p>عيادة info@clinic.example.com</p>".encode())
        case "/about":
            return httpx.Response(302, headers={"location": "http://[broken"})
    return httpx.Response(404)


async def test_an_unknown_charset_is_read_as_utf8():
    async with SafeFetcher(transport=httpx.MockTransport(_site), skip_dns_check=True) as f:
        assert "عيادة" in (await f.get("https://clinic.example.com/contact")).text


async def test_a_malformed_redirect_is_an_unsafe_url():
    async with SafeFetcher(transport=httpx.MockTransport(_site), skip_dns_check=True) as f:
        with pytest.raises(UnsafeURLError):
            await f.get("https://clinic.example.com/about")


async def test_broken_pages_do_not_lose_the_rest_of_the_site():
    r = await research_website(
        "https://clinic.example.com/", country="SA", transport=httpx.MockTransport(_site), skip_dns_check=True
    )
    assert r.reachable and {p.kind for p in r.pages} == {"home", "contact"}


@pytest.mark.parametrize("url", ["http://[::1", "https://[bad]/x"])
def test_an_unparsable_url_is_unsafe(url):
    with pytest.raises(UnsafeURLError):
        validate_url_shape(url)


@pytest.mark.parametrize("host", ["a..com", "a" * 70 + ".com"])
async def test_a_host_that_is_not_a_dns_name_is_unsafe(host):
    with pytest.raises(UnsafeURLError):
        await public_addresses(host)
    with pytest.raises(webhooks.WebhookError):
        await webhooks.check_url(f"https://{host}/hook")
