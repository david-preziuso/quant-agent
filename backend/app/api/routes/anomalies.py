"""Anomalies API."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AnomalyRecord, ResearchRun
from app.db.session import get_db
from app.schemas.domain import MarketAnomaly

router = APIRouter(prefix="/anomalies", tags=["anomalies"])


@router.get("", response_model=list[MarketAnomaly])
async def list_anomalies(
    run_id: UUID = Query(..., alias="runId"),
    db: AsyncSession = Depends(get_db),
) -> list[MarketAnomaly]:
    run = await db.get(ResearchRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Research run not found")
    rows = (
        await db.execute(
            select(AnomalyRecord)
            .where(AnomalyRecord.research_run_id == run_id)
            .order_by(AnomalyRecord.severity.desc())
        )
    ).scalars().all()
    results: list[MarketAnomaly] = []
    for row in rows:
        if row.payload:
            results.append(MarketAnomaly.model_validate(row.payload))
        else:
            results.append(
                MarketAnomaly(
                    anomaly_id=row.id,
                    symbol=row.symbol,
                    anomaly_type=row.anomaly_type,  # type: ignore[arg-type]
                    severity=row.severity,
                    description=row.description,
                    supporting_metrics=row.supporting_metrics or {},
                    as_of=row.as_of,
                )
            )
    return results
