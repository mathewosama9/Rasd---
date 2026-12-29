"""The Celery tasks themselves: routing, locks, retries and the recovery of interrupted runs."""

import threading
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from redis.exceptions import ConnectionError as RedisDown
from redis.exceptions import LockNotOwnedError
from sqlalchemy import select, update

from app.core.redis import sync_redis
from app.models import Business, Campaign, CampaignRun, Workspace
from app.models.enums import CampaignStatus
from app.research.pipeline import start_new_run
from app.workers import tasks
from app.workers.celery_app import celery_app
from tests.conftest import make_user


def test_every_scheduled_and_routed_task_exists():
    names = {e["task"] for e in celery_app.conf.beat_schedule.values()} | set(celery_app.conf.task_routes)
    assert names <= set(celery_app.tasks)


class _Lock:
    def __init__(self, *errors):
        self.errors, self.calls, self.third = list(errors), 0, threading.Event()

    def extend(self, *_, **__):
        self.calls += 1
        if self.calls >= 3:
            self.third.set()
        if self.errors:
            raise self.errors.pop(0)


def test_one_redis_error_does_not_end_the_lock_renewal(monkeypatch):
    monkeypatch.setattr(tasks, "LOCK_RENEW_EVERY", 0.01)
    lock, stop = _Lock(RedisDown("blip")), threading.Event()
    t = threading.Thread(target=tasks._keep_lock, args=(lock, stop), daemon=True)
    t.start()
    assert lock.third.wait(5), "renewal stopped after one error"
    stop.set()
    t.join(5)
    assert not t.is_alive()


def test_a_lost_lock_is_not_renewed(monkeypatch):
    monkeypatch.setattr(tasks, "LOCK_RENEW_EVERY", 0.01)
    lock = _Lock(LockNotOwnedError("taken"))
    tasks._keep_lock(lock, threading.Event())
    assert lock.calls == 1


def test_a_run_is_executed_by_one_worker_at_a_time(monkeypatch):
    ran, second = [], []

    async def fake(campaign_id, run_id):
        copy = threading.Thread(target=lambda: second.append(tasks.run_campaign.run(str(campaign_id), str(run_id))))
        copy.start()
        copy.join(10)
        ran.append(run_id)
        return "completed"

    monkeypatch.setattr(tasks, "_run", fake)
    rid = uuid.uuid4()
    assert tasks.run_campaign.run(str(uuid.uuid4()), str(rid)) == "completed"
    assert second == [None] and ran == [rid]
    assert not sync_redis().exists(f"lock:run:{rid}")


def test_a_crashed_run_is_retried_and_frees_its_lock(monkeypatch):
    async def crash(*_):
        raise RuntimeError("database restarted")

    asked = {}

    def retry(**kw):
        asked.update(kw)
        return RuntimeError("retry requested")

    monkeypatch.setattr(tasks, "_run", crash)
    monkeypatch.setattr(tasks.run_campaign, "retry", retry)
    rid = uuid.uuid4()
    with pytest.raises(RuntimeError, match="retry requested"):
        tasks.run_campaign.run(str(uuid.uuid4()), str(rid))
    assert asked["countdown"] == 60
    assert not sync_redis().exists(f"lock:run:{rid}")


@pytest.mark.parametrize(
    ("task", "body", "lock"),
    [
        ("deliver_notifications", "_deliver", "lock:notify-deliver"),
        ("deliver_webhooks", "_deliver_webhooks", "lock:webhooks-deliver"),
        ("write_outreach_drafts", "_write_outreach_drafts", "lock:outreach-write"),
        ("send_outreach", "_send_outreach", "lock:outreach-send"),
    ],
)
def test_queue_tasks_never_overlap(monkeypatch, task, body, lock):
    calls = []

    async def fake():
        calls.append(1)
        return {"sent": 1}

    monkeypatch.setattr(tasks, body, fake)
    run = getattr(tasks, task)
    held = sync_redis().lock(lock, timeout=30)
    assert held.acquire(blocking=False)
    try:
        assert "skipped" in run() and not calls
    finally:
        held.release()
    assert run() == {"sent": 1} and run() == {"sent": 1}  # the lock is freed after each run


async def _campaign(db, ws, status: CampaignStatus, idle: timedelta) -> CampaignRun:
    c = Campaign(workspace_id=ws.id, name="C", country="SA", industry="dental_clinics", status=status, settings={})
    db.add(c)
    await db.flush()
    run = await start_new_run(db, c)
    await db.commit()
    await db.execute(update(CampaignRun).where(CampaignRun.id == run.id).values(updated_at=datetime.now(UTC) - idle))
    await db.commit()
    return run


async def test_only_idle_active_runs_are_recovered(db, monkeypatch):
    _, ws = await make_user(db)
    hour = timedelta(hours=1)
    stalled = await _campaign(db, ws, CampaignStatus.QUEUED, hour)
    others = [
        await _campaign(db, ws, CampaignStatus.QUEUED, timedelta(0)),
        await _campaign(db, ws, CampaignStatus.PAUSED, hour),
        await _campaign(db, ws, CampaignStatus.CANCELLED, hour),
    ]
    sent = []
    monkeypatch.setattr(tasks, "run_campaign", SimpleNamespace(delay=lambda c, r: sent.append(r)))
    await tasks._recover(10)
    assert str(stalled.id) in sent and not {str(r.id) for r in others} & set(sent)


async def test_retention_follows_each_workspace(db):
    _, short = await make_user(db)
    _, default = await make_user(db)
    await db.execute(update(Workspace).where(Workspace.id == short.id).values(settings={"retention_days": 30}))
    rows = {}
    for ws in (short, default):
        for days in (10, 60):
            b = Business(workspace_id=ws.id, name="B", normalized_name=f"b{days}")
            db.add(b)
            await db.flush()
            rows[ws.id, days] = b.id
            await db.commit()
            old = datetime.now(UTC) - timedelta(days=days)
            await db.execute(update(Business).where(Business.id == b.id).values(updated_at=old))
    await db.commit()
    await tasks._retention()
    deleted = set(await db.scalars(select(Business.id).where(Business.deleted_at.is_not(None))))
    gone = {k for k, i in rows.items() if i in deleted}
    assert gone == {(short.id, 60)}


async def test_a_crashed_pipeline_is_recorded_as_failed(db, monkeypatch):
    """A crash rolls the session back; the failure must still be written, or the run is recovered for ever."""
    _, ws = await make_user(db)
    run = await _campaign(db, ws, CampaignStatus.QUEUED, timedelta(0))
    run_id, campaign_id = run.id, run.campaign_id

    async def crash(self):
        raise RuntimeError("INSERT ... secret")

    monkeypatch.setattr("app.research.pipeline.CampaignPipeline._discover_and_research", crash)
    assert await tasks._run(campaign_id, run_id) == "failed"
    status, error = (
        await db.execute(select(Campaign.status, Campaign.last_error).where(Campaign.id == campaign_id))
    ).one()
    assert status == CampaignStatus.FAILED and error == "Internal error (RuntimeError)"
