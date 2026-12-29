"""Odd input is the caller's mistake: every route answers 4xx (or a normal reply), never a server error."""

import re
import uuid

import httpx
import pytest

from tests.conftest import login

V1 = "/api/v1"
# Text PostgreSQL cannot store, numbers past bigint, and values that are not what the parameter means.
QUERY_VALUES = ("", "\x00", "%", "not-valid", "-1", "0", "99999999999999999999", "2024-13-45", "é" * 300)
SKIP = {"/campaigns/{campaign_id}/events"}  # an endless stream


@pytest.fixture
async def raw(app, owner):
    """A signed-in client that gets the 500 reply instead of the exception."""
    signed_in = await login(app, owner[0].email)
    c = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test",
        cookies=signed_in.cookies, headers={"x-csrf-token": signed_in.headers["x-csrf-token"]},
    )
    await signed_in.aclose()
    yield c
    await c.aclose()


async def _sweep(app, c: httpx.AsyncClient) -> list[tuple[str, str, str]]:
    crashed = []
    for path, ops in app.openapi()["paths"].items():
        op = ops.get("get")
        if op is None or path.removeprefix(V1) in SKIP:
            continue
        url = re.sub(r"\{\w+\}", lambda _: str(uuid.uuid4()), path)
        required = {
            p["name"]: "x" for p in op.get("parameters", []) if p["in"] == "query" and p.get("required")
        }
        for name in [p["name"] for p in op.get("parameters", []) if p["in"] == "query"]:
            for value in QUERY_VALUES:
                r = await c.get(url, params={**required, name: value})
                if r.status_code >= 500:
                    crashed.append((path, name, value[:20]))
    return crashed


async def test_odd_query_values_are_never_a_server_error(app, raw):
    crashed = await _sweep(app, raw)
    assert not crashed, crashed


async def test_odd_query_values_on_admin_pages_are_never_a_server_error(app, platform_admin, raw):
    crashed = await _sweep(app, raw)
    assert not crashed, crashed


@pytest.mark.parametrize(("path", "body"), [
    ("/leads/bulk", {"ids": [str(uuid.uuid4())], "action": "set_status", "value": "no-such-status"}),
    ("/leads/bulk", {"ids": [str(uuid.uuid4())], "action": "set_status"}),
    ("/leads", {"name": "Clinic \x00"}),
    ("/suppression", {"kind": "email", "value": "a\x00@b.com"}),
    ("/campaigns/parse-spec", {"text": "dental \x00 clinics"}),
])
async def test_odd_bodies_are_never_a_server_error(raw, path, body):
    assert (await raw.post(V1 + path, json=body)).status_code < 500


def test_control_characters_in_scraped_text_do_not_break_the_excel_file():
    """Excel files cannot hold them, and one such business name must not lose the customer the whole export."""
    import io

    from openpyxl import load_workbook

    from app.services.exports import COLUMNS, to_xlsx

    row = ["Clinic\x0b one\x02", *[""] * (len(COLUMNS) - 1)]
    sheet = load_workbook(io.BytesIO(to_xlsx([row], {"Campaign": "A\x01b"})))["Leads"]
    assert sheet["A2"].value == "Clinic one"
