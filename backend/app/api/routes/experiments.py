"""Experiment history for review: every backtest across all runs."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.services.experiment_history import list_experiments

router = APIRouter(tags=["experiments"])


@router.get("/experiments")
async def get_experiments(
    limit: int = Query(1000, ge=1, le=5000),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await list_experiments(db, limit=limit)
