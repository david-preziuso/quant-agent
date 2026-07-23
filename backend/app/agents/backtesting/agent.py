"""Backtesting Agent — deterministic engine wrapper with persistence."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.backtesting.engine import backtest_result_metrics, run_backtest
from app.db.models import BacktestResultRecord
from app.logging_config import get_logger
from app.schemas.domain import BacktestResult, ResearchPlan
from app.services.market_data import Downloader, ingest_universe

logger = get_logger(__name__)


class BacktestingAgent:
    """Load market data, run the deterministic backtester, optionally persist."""

    def __init__(self, downloader: Downloader | None = None) -> None:
        self._downloader = downloader

    async def run(
        self,
        session: AsyncSession,
        plan: ResearchPlan,
        *,
        research_run_id: UUID | None = None,
        persist: bool = True,
    ) -> BacktestResult:
        symbols = list(dict.fromkeys([*(s.upper() for s in plan.asset_universe), plan.benchmark.upper()]))
        # Extra warmup for rolling features (SMA_50 etc.)
        span_days = max((plan.backtest_end - plan.backtest_start).days, 1)
        lookback_days = span_days + 90

        bars = await ingest_universe(
            session,
            symbols,
            lookback_days=lookback_days,
            as_of=plan.backtest_end,
            downloader=self._downloader,
        )

        asset_bars = {
            s.upper(): bars[s.upper()]
            for s in plan.asset_universe
            if s.upper() in bars
        }
        bench_key = plan.benchmark.upper()
        benchmark_frame = bars.get(bench_key)

        trades, equity_curve = run_backtest(
            plan,
            asset_bars,
            benchmark_frame=benchmark_frame,
        )
        metrics = backtest_result_metrics(trades, equity_curve)

        result = BacktestResult(
            plan_id=plan.plan_id,
            hypothesis_id=plan.hypothesis_id,
            config_snapshot=plan.model_dump(mode="json"),
            metrics=metrics,
            trades=trades,
            equity_curve=equity_curve,
        )

        logger.info(
            "backtest_complete",
            plan_id=str(plan.plan_id),
            n_trades=metrics.n_trades,
            total_return=metrics.total_return,
            sharpe=metrics.sharpe,
        )

        if persist and research_run_id is not None:
            await self._persist(session, result)

        return result

    async def _persist(self, session: AsyncSession, result: BacktestResult) -> None:
        session.add(
            BacktestResultRecord(
                id=result.result_id,
                hypothesis_id=result.hypothesis_id,
                plan_id=result.plan_id,
                metrics=result.metrics.model_dump(mode="json"),
                trades=[t.model_dump(mode="json") for t in result.trades],
                equity_curve=[e.model_dump(mode="json") for e in result.equity_curve],
                config_snapshot=result.config_snapshot,
            )
        )
        await session.flush()
