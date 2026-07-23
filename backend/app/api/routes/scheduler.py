"""Scheduler status API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.scheduler.jobs import get_scheduler_status

router = APIRouter(prefix="/scheduler", tags=["scheduler"])


@router.get("/status")
async def scheduler_status() -> dict[str, Any]:
    return get_scheduler_status()
