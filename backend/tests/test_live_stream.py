"""The live monitor keeps one request open for as long as the page is."""

from types import SimpleNamespace

from app.api.v1.campaigns import stream_events
from app.models import Campaign
from app.models.enums import CampaignStatus
from tests.conftest import make_user


async def test_an_open_monitor_holds_no_database_connection(db):
    user, ws = await make_user(db)
    c = Campaign(
        workspace_id=ws.id, name="C", country="SA", industry="x", status=CampaignStatus.COMPLETED, settings={}
    )
    db.add(c)
    await db.commit()
    principal = SimpleNamespace(user=user, workspace_id=ws.id)
    await stream_events(c.id, principal, db, SimpleNamespace())
    assert not db.in_transaction()
