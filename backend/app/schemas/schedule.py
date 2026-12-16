import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class ScheduleIn(BaseModel):
    frequency: Literal["weekly", "monthly"]
    active: bool = True
    # When the next cycle starts; by default one period from now (or the schedule's current date when unchanged).
    next_run_at: datetime | None = None


class CycleOut(BaseModel):
    id: uuid.UUID
    name: str
    status: str
    new_clients: int
    credits_used: int
    created_at: datetime


class ScheduleOut(BaseModel):
    id: uuid.UUID
    campaign_id: uuid.UUID
    campaign_name: str
    frequency: str
    active: bool
    next_run_at: datetime
    paused_reason: str | None
    paused_at: datetime | None
    last_run_at: datetime | None
    last_cycle: CycleOut | None
    created_at: datetime


class ScheduleSummary(BaseModel):
    active: int
    due_today: int
    paused: dict[str, int]
