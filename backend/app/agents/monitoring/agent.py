"""Market Monitoring Agent — deterministic anomaly detection over ingested OHLCV."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.monitoring.detectors import detect_anomalies_for_symbol, rank_anomalies
from app.db.models import AnomalyRecord, ResearchOpportunityRecord
from app.logging_config import get_logger
from app.schemas.agents import MonitoringRequest, MonitoringResult
from app.schemas.domain import MarketAnomaly, ResearchOpportunity
from app.services.market_data import Downloader, ingest_universe
from app.services.opportunities import aggregate_opportunities

logger = get_logger(__name__)


class MarketMonitoringAgent:
    """Analyze price/volume data and emit structured MarketAnomaly objects."""

    def __init__(self, downloader: Downloader | None = None) -> None:
        self._downloader = downloader

    async def run(
        self,
        session: AsyncSession,
        request: MonitoringRequest,
        *,
        research_run_id: UUID | None = None,
        persist: bool = True,
        max_anomalies: int | None = 50,
    ) -> MonitoringResult:
        bars = await ingest_universe(
            session,
            request.universe,
            lookback_days=request.lookback_days,
            as_of=request.as_of,
            downloader=self._downloader,
        )

        anomalies: list[MarketAnomaly] = []
        assets_analyzed = 0
        for symbol in request.universe:
            key = symbol.upper()
            frame = bars.get(key)
            if frame is None or frame.empty:
                continue
            assets_analyzed += 1
            anomalies.extend(
                detect_anomalies_for_symbol(key, frame, as_of=request.as_of)
            )

        ranked = rank_anomalies(anomalies, limit=max_anomalies)
        opportunities = aggregate_opportunities(ranked)
        logger.info(
            "monitoring_complete",
            assets_analyzed=assets_analyzed,
            anomalies=len(ranked),
            opportunities=len(opportunities),
        )

        if persist and research_run_id is not None:
            await self._persist(session, research_run_id, ranked, opportunities)

        return MonitoringResult(
            anomalies=ranked,
            opportunities=opportunities,
            assets_analyzed=assets_analyzed,
        )

    async def _persist(
        self,
        session: AsyncSession,
        research_run_id: UUID,
        anomalies: list[MarketAnomaly],
        opportunities: list[ResearchOpportunity],
    ) -> None:
        for a in anomalies:
            session.add(
                AnomalyRecord(
                    id=a.anomaly_id,
                    research_run_id=research_run_id,
                    symbol=a.symbol,
                    anomaly_type=a.anomaly_type.value,
                    severity=a.severity,
                    description=a.description,
                    supporting_metrics=a.supporting_metrics,
                    as_of=a.as_of,
                    payload=a.model_dump(mode="json"),
                )
            )
        for opp in opportunities:
            session.add(
                ResearchOpportunityRecord(
                    id=opp.opportunity_id,
                    research_run_id=research_run_id,
                    symbol=opp.symbol,
                    as_of=opp.as_of,
                    opportunity_score=opp.opportunity_score,
                    priority=opp.priority.value,
                    summary=opp.summary,
                    payload=opp.model_dump(mode="json"),
                    anomaly_ids=[str(x) for x in opp.anomaly_ids],
                )
            )
        await session.flush()
