"""Backtesting Agent — deterministic engine wrapper with persistence."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.backtesting.engine import backtest_result_metrics, run_backtest
from app.db.models import BacktestResultRecord
from app.logging_config import get_logger
from app.schemas.domain import BacktestResult, ExperimentMode, ResearchPlan, ValidationStage
from app.services.market_data import Downloader, ingest_universe

logger = get_logger(__name__)


def _cost_scenario_metrics(plan, asset_bars, curve_trades, benchmark_frame):
    """Re-mark the portfolio curve at 0 bps (gross) and each scenario cost."""
    from app.agents.backtesting.engine import build_equity_curve
    from app.services.transaction_costs import DEFAULT_BPS_SCENARIOS

    out = {}
    for bps in (0.0, *DEFAULT_BPS_SCENARIOS):
        curve = build_equity_curve(
            asset_bars,
            curve_trades,
            benchmark_frame=benchmark_frame,
            backtest_start=plan.backtest_start,
            backtest_end=plan.backtest_end,
            transaction_cost_bps=bps,
        )
        out[float(bps)] = backtest_result_metrics(curve_trades, curve)
    return out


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
        from app.services.event_study import (
            aggregate_event_metrics,
            attach_event_matched_excess,
            run_event_study,
        )
        from app.services.oos_validation import apply_oos_split_to_plan

        symbols = list(
            dict.fromkeys([*(s.upper() for s in plan.asset_universe), plan.benchmark.upper()])
        )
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

        working_plan = plan
        if plan.validation_stage in {
            ValidationStage.OUT_OF_SAMPLE,
            ValidationStage.ROBUSTNESS,
        } and plan.in_sample_end is None:
            working_plan = apply_oos_split_to_plan(plan)

        use_event_study = (
            working_plan.experiment_mode == ExperimentMode.EVENT_STUDY
            or len(working_plan.asset_universe) >= 5
        )

        # For event studies, attach chronological IS/OOS windows even in DISCOVERY
        # so metrics can be reported separately without changing execution window.
        if use_event_study and working_plan.in_sample_end is None:
            from app.services.oos_validation import apply_three_period_to_plan

            working_plan = apply_three_period_to_plan(working_plan)

        # Never execute over the final holdout unless this run IS the holdout
        # evaluation: otherwise its trades leak into the headline metrics and
        # gates while the result is labelled "UNTOUCHED".
        exposure = working_plan.period_exposure or {}
        hold_start_raw = exposure.get("finalHoldoutStart")
        if (
            hold_start_raw
            and working_plan.validation_stage != ValidationStage.FINAL_HOLDOUT
        ):
            from datetime import date as _date
            from datetime import timedelta as _td

            exec_end = _date.fromisoformat(str(hold_start_raw)) - _td(days=1)
            if exec_end < working_plan.backtest_end:
                working_plan = working_plan.model_copy(update={"backtest_end": exec_end})

        if use_event_study:
            bt_start = working_plan.backtest_start
            if (
                working_plan.validation_stage
                in {ValidationStage.OUT_OF_SAMPLE, ValidationStage.ROBUSTNESS}
                and working_plan.out_of_sample_start is not None
            ):
                bt_start = working_plan.out_of_sample_start
            trades, metrics = run_event_study(
                asset_universe=list(working_plan.asset_universe),
                bars_by_symbol=asset_bars,
                entry_rules=working_plan.entry_rules,
                exit_rules=working_plan.exit_rules,
                horizons=list(working_plan.horizons) or None,
                transaction_cost_bps=working_plan.transaction_cost_bps,
                backtest_start=bt_start,
                backtest_end=working_plan.backtest_end,
                benchmark_frame=benchmark_frame,
            )
            # Still build a portfolio equity curve for the primary holding period
            # so dashboards/PDF retain a chart when possible.
            portfolio_plan = working_plan.model_copy(
                update={"experiment_mode": ExperimentMode.PORTFOLIO}
            )
            _pf_trades, equity_curve = run_backtest(
                portfolio_plan,
                asset_bars,
                benchmark_frame=benchmark_frame,
            )
            if equity_curve:
                base = backtest_result_metrics(_pf_trades, equity_curve)
                metrics = aggregate_event_metrics(trades, equity_curve_metrics=base)
            curve_trades = _pf_trades
        else:
            trades, equity_curve = run_backtest(
                working_plan,
                asset_bars,
                benchmark_frame=benchmark_frame,
            )
            curve_trades = trades
            trades = attach_event_matched_excess(trades, benchmark_frame)
            base = backtest_result_metrics(trades, equity_curve)
            metrics = aggregate_event_metrics(trades, equity_curve_metrics=base)

        if working_plan.in_sample_end and working_plan.out_of_sample_start:
            is_trades = [
                t
                for t in trades
                if (t.signal_date or t.entry_date) <= working_plan.in_sample_end
            ]
            oos_trades = [
                t
                for t in trades
                if (t.signal_date or t.entry_date) >= working_plan.out_of_sample_start
            ]
            is_m = aggregate_event_metrics(is_trades)
            oos_m = aggregate_event_metrics(oos_trades)

            def _period_dict(m) -> dict[str, float]:
                out: dict[str, float] = {
                    "n_trades": float(m.n_trades),
                    "event_count": float(m.event_count or m.n_trades),
                    "event_mean_excess_return": float(m.event_mean_excess_return or 0.0),
                    "event_median_excess_return": float(
                        m.event_median_excess_return or 0.0
                    ),
                    "win_rate": float(m.win_rate),
                    "average_trade_return": float(m.average_trade_return),
                }
                if m.event_excess_ci_low is not None:
                    out["event_excess_ci_low"] = float(m.event_excess_ci_low)
                if m.event_excess_ci_high is not None:
                    out["event_excess_ci_high"] = float(m.event_excess_ci_high)
                return out

            metrics = metrics.model_copy(
                update={
                    "in_sample_metrics": _period_dict(is_m),
                    "out_of_sample_metrics": _period_dict(oos_m),
                }
            )

        # Final holdout slice when three-period exposure is present
        hold_start = exposure.get("finalHoldoutStart")
        hold_end = exposure.get("finalHoldoutEnd")
        if hold_start and hold_end:
            from datetime import date as date_cls

            hs = date_cls.fromisoformat(str(hold_start))
            he = date_cls.fromisoformat(str(hold_end))
            hold_trades = [
                t
                for t in trades
                if hs <= (t.signal_date or t.entry_date) <= he
            ]
            # Only compute holdout metrics when stage explicitly requests it
            if working_plan.validation_stage == ValidationStage.FINAL_HOLDOUT:
                hold_m = aggregate_event_metrics(hold_trades)
                metrics = metrics.model_copy(
                    update={
                        "final_holdout_metrics": {
                            "n_trades": float(hold_m.n_trades),
                            "event_count": float(hold_m.event_count or hold_m.n_trades),
                            "event_mean_excess_return": float(
                                hold_m.event_mean_excess_return or 0.0
                            ),
                            "win_rate": float(hold_m.win_rate),
                        }
                    }
                )
            else:
                # Record exposure metadata without evaluating holdout
                metrics = metrics.model_copy(
                    update={
                        "period_exposure": {
                            **{k: str(v) for k, v in exposure.items()},
                            "final_holdout_status": "UNTOUCHED",
                        }
                    }
                )

        from app.services.transaction_costs import apply_transaction_cost_scenarios
        from app.services.signal_vs_strategy import signal_vs_strategy_assessment

        scenario_metrics = None
        if equity_curve:
            scenario_metrics = _cost_scenario_metrics(
                working_plan, asset_bars, curve_trades, benchmark_frame
            )
        metrics = apply_transaction_cost_scenarios(
            metrics,
            trades,
            scenario_metrics=scenario_metrics,
            applied_bps_per_side=working_plan.transaction_cost_bps,
        )
        svs = signal_vs_strategy_assessment(metrics)
        if svs.get("flag"):
            metrics = metrics.model_copy(
                update={"signal_vs_strategy_flag": str(svs["flag"])}
            )

        result = BacktestResult(
            plan_id=plan.plan_id,
            hypothesis_id=plan.hypothesis_id,
            config_snapshot=working_plan.model_dump(mode="json"),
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
            event_mean_excess=metrics.event_mean_excess_return,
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
