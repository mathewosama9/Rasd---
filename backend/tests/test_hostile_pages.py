"""One broken link, script or cell must not lose the rest of the site, list or campaign."""

import io
import zipfile

import httpx
import pytest
from openpyxl import Workbook

from app.core.safe_http import _decode
from app.models import Campaign
from app.models.enums import CampaignStatus
from app.research.enrichment.normalize import parse_json
from app.research.enrichment.website import research_website
from app.research.pipeline import execute_campaign
from app.research.providers.directories import profile_links
from app.services.imports import ImportError_, encode_rows, parse_import

PAGE = "https://smile-clinic.sa/"
BAD_LINK = '<a href="http://[contact-form]">Contact</a>'
MAIL = '<a href="mailto:info@smile-clinic.sa">Mail</a>'


def _serve(html: str) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/":
            return httpx.Response(404)
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=html)

    return httpx.MockTransport(handler)


async def _research(html: str):
    return await research_website(PAGE, country="SA", transport=_serve(html), skip_dns_check=True)


def _ld(body: str) -> str:
    return f'<script type="application/ld+json">{body}</script>'


@pytest.mark.parametrize(
    "broken",
    [
        BAD_LINK,
        _ld("[" * 100_000),
        _ld('{"@type":"Dentist","url":"x","openingHours":[{"opens":"09:00"},"Mo-Fr"]}'),
        _ld('{"@type":"Dentist","sameAs":"http://[x"}'),
    ],
    ids=["link", "deep-json", "opening-hours", "same-as"],
)
async def test_one_broken_part_does_not_lose_the_contacts(broken):
    r = await _research(f"<title>Clinic</title>{broken}{MAIL}")
    assert [c.value for c in r.contacts.contacts if "@" in c.value] == ["info@smile-clinic.sa"]


def test_a_broken_link_does_not_lose_a_directory_page():
    html = f'{BAD_LINK}<a href="/company/smile">Smile</a>'
    assert profile_links(html, "https://smile-list.sa/list", "smile-list.sa")


async def test_structured_data_never_holds_text_the_database_refuses():
    r = await _research(_ld('{"@type":"Dentist","url":"x","name":"Smile\\u0000","description":"Hi \\ud83d"}'))
    assert (r.structured_name, r.description) == ("Smile", "Hi")


@pytest.mark.parametrize(
    ("text", "value"),
    [
        (r'{"a":"x\u0000y"}', {"a": "xy"}),
        (r'{"a":"x\\u0000u0000"}', {"a": r"x\u0000u0000"}),  # an escaped backslash, not a NUL
        (r'{"a\u0000":["\ud83d","\ud83d\ude00"]}', {"a": ["", "\U0001f600"]}),
    ],
)
def test_json_text_is_cleaned_after_decoding(text, value):
    assert parse_json(text) == value


@pytest.mark.parametrize("charset", ["punycode", "undefined", "unicode_escape", "idna", "utf-7", "a\0b"])
def test_only_web_charsets_are_used(charset):
    assert _decode("عيادة \\u0041".encode(), charset) == "عيادة \\u0041"


# Imports ---------------------------------------------------------------------------------------------


def _damaged_xlsx() -> bytes:
    wb, good, bad = Workbook(), io.BytesIO(), io.BytesIO()
    wb.active.append(["Name", "Phone"])
    wb.save(good)
    with zipfile.ZipFile(good) as src, zipfile.ZipFile(bad, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            dst.writestr(name, data[: len(data) // 2] if "sheet1" in name else data)
    return bad.getvalue()


@pytest.mark.parametrize(
    ("name", "content"),
    [("a.csv", b"name,phone\n" + b"x" * 200_000 + b",0112345678\n"), ("a.xlsx", _damaged_xlsx())],
    ids=["huge-cell", "damaged-sheet"],
)
def test_an_unreadable_file_is_refused_with_a_reason(name, content):
    with pytest.raises(ImportError_):
        parse_import(name, content)


def test_odd_cells_do_not_lose_the_list():
    rows, _ = parse_import("a.csv", b"name,phone,instagram\rA\x00B,0112345678,http://[bad/x\rC,0112345679,c.shop\r")
    assert [(r["name"], r["social_urls"]) for r in rows] == [
        ("AB", []),
        ("C", ["https://www.instagram.com/c.shop"]),
    ]
    assert "\\u0000" not in "".join(encode_rows(rows))


async def test_a_nul_in_an_import_row_does_not_fail_the_run(client, db, dispatched):
    row = '{"name":"Smile\\u0000 Dental","phone":"+966112345678"}'
    body = {
        "name": "Mine",
        "country": "SA",
        "city": "Riyadh",
        "industry": "dental_clinics",
        "start": True,
        "sources": [{"provider_key": "import", "manual_urls": [row]}],
        "settings": {"ai_analysis": False},
    }
    res = await client.post("/api/v1/campaigns", json=body)
    assert res.status_code == 201, res.text
    campaign_id, run_id = dispatched[-1]
    await execute_campaign(db, campaign_id, run_id)
    campaign = await db.get(Campaign, campaign_id)
    assert campaign.status == CampaignStatus.COMPLETED, campaign.last_error
