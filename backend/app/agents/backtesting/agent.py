"""Backtesting Agent — deterministic engine wrapper with persistence."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.backtesting.engine import backtest_result_metrics, run_backtest
from app.db.models import BacktestResultRecord
from app.logging_config import get_logger
from app.schemas.domain import (
    BacktestResult,
    ExperimentMode,
    FeatureName,
    ResearchPlan,
    ValidationStage,
)
from app.services.market_data import Downloader, ingest_universe
from app.services.methodology import METHODOLOGY_VERSION

logger = get_logger(__name__)


def _return_distribution(equity_curve) -> dict:
    """Per-period Sharpe, skew and kurtosis of the idea's returns (for deflated Sharpe).

    Preferred basis is the hedged curve: each position offset by the benchmark
    over its own holding days, 0 when flat. A portfolio that merely tracks the
    market then gets a Sharpe near zero, and idle days do not count as
    underperformance. Falls back to strategy minus benchmark daily return, then
    to raw returns, for curves without those series.
    """
    import numpy as np

    if not equity_curve or len(equity_curve) < 3:
        return {}
    hedged_vals = [getattr(p, "hedged_equity", None) for p in equity_curve]
    bench_vals = [getattr(p, "benchmark_equity", None) for p in equity_curve]
    if all(isinstance(h, (int, float)) and h > 0 for h in hedged_vals):
        he = np.array(hedged_vals, dtype=float)
        r = he[1:] / he[:-1] - 1.0
        basis = "hedged_vs_benchmark"
    else:
        eq = np.array([p.equity for p in equity_curve], dtype=float)
        r = eq[1:] / eq[:-1] - 1.0
        basis = "raw"
        if all(isinstance(b, (int, float)) and b > 0 for b in bench_vals):
            be = np.array(bench_vals, dtype=float)
            r = r - (be[1:] / be[:-1] - 1.0)
            basis = "active_vs_benchmark"
    r = r[np.isfinite(r)]
    if len(r) < 3:
        return {}
    sd = float(np.std(r, ddof=1))
    if sd <= 1e-15:
        return {}
    z = (r - r.mean()) / sd
    return {
        "sharpe_per_period": float(r.mean() / sd),
        "sharpe_basis": basis,
        "returns_skew": float(np.mean(z**3)),
        "returns_kurtosis": float(np.mean(z**4)),
        "n_return_periods": int(len(r)),
    }


# A plan holding at least this share of the index's current members is an
# index-wide test, so former members belong in it too.
INDEX_WIDE_SHARE = 0.95


def _expand_index_universe(plan, membership):
    """Add former members to an index-wide universe (survivorship control)."""
    current = {t for t in membership.intervals if membership.is_member(t, plan.backtest_end)}
    universe = [s.upper() for s in plan.asset_universe]
    if not current or len(current & set(universe)) < INDEX_WIDE_SHARE * len(current):
        return plan
    former = [
        t
        for t in membership.members_between(plan.backtest_start, plan.backtest_end)
        if t not in current
    ]
    expanded = list(dict.fromkeys([*universe, *former]))
    if len(expanded) == len(universe):
        return plan
    return plan.model_copy(update={"asset_universe": expanded})


def _apply_point_in_time(asset_bars, universe, membership, start, end):
    """Tag each bar with index membership and measure price-data coverage.

    Returns (tagged bars, summary). Tickers not in the membership history
    (ETFs, non-index symbols) are left untouched.
    """
    import pandas as pd

    from app.agents.backtesting.engine import INDEX_MEMBER_COLUMN

    days = pd.bdate_range(start, end)
    tagged = dict(asset_bars)
    expected = covered = 0
    members_in_window = with_data = 0
    former_in_window = former_with_data = 0
    for sym in dict.fromkeys(s.upper() for s in universe):
        if sym not in membership:
            continue
        member_days = membership.mask(sym, days)
        n_member = int(member_days.sum())
        if n_member == 0:
            # An index stock that was never a member during the window is never
            # tradable in it. Leaving it untagged would treat it like an ETF and
            # trade it on every day (a reused ticker can then bring in an
            # unrelated, illiquid security).
            frame = asset_bars.get(sym)
            if frame is not None and not frame.empty:
                tagged[sym] = frame.assign(**{INDEX_MEMBER_COLUMN: False})
            continue
        members_in_window += 1
        is_former = not membership.is_member(sym, end)
        former_in_window += is_former
        expected += n_member
        frame = asset_bars.get(sym)
        if frame is None or frame.empty:
            continue
        with_data += 1
        former_with_data += is_former
        frame_days = pd.to_datetime(frame.index).normalize()
        covered += int((member_days & days.isin(frame_days)).sum())
        tagged[sym] = frame.assign(**{INDEX_MEMBER_COLUMN: membership.mask(sym, frame_days)})
    summary = {
        "members_in_window": members_in_window,
        "members_with_data": with_data,
        "former_members_in_window": former_in_window,
        "former_members_with_data": former_with_data,
        "member_day_coverage": (covered / expected) if expected else 1.0,
    }
    return tagged, summary


def _cost_scenario_metrics(plan, asset_bars, curve_trades, benchmark_frame):
    """Re-mark the portfolio curve at 0 bps (gross) and each scenario cost."""
    from app.agents.backtesting.engine import build_equity_curves
    from app.services.transaction_costs import DEFAULT_BPS_SCENARIOS

    curves = build_equity_curves(
        asset_bars,
        curve_trades,
        (0.0, *DEFAULT_BPS_SCENARIOS),
        benchmark_frame=benchmark_frame,
        backtest_start=plan.backtest_start,
        backtest_end=plan.backtest_end,
    )
    return {bps: backtest_result_metrics(curve_trades, c) for bps, c in curves.items()}


MAX_STORED_TRADES = 5000
WARMUP_CALENDAR_DAYS = 330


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
            cost_summary,
            primary_horizon_trades,
            run_event_study,
        )
        from app.services.oos_validation import apply_oos_split_to_plan

        membership = None
        if len(plan.asset_universe) >= 5:
            from app.services.universe import get_membership

            membership = get_membership()
        if membership is not None:
            plan = _expand_index_universe(plan, membership)

        symbols = list(
            dict.fromkeys([*(s.upper() for s in plan.asset_universe), plan.benchmark.upper()])
        )
        # Calendar-day warm-up before the backtest start: enough for 50-day
        # features and the benchmark's 200-day regime filter.
        from datetime import timedelta as _warm_td

        bars = await ingest_universe(
            session,
            symbols,
            start=plan.backtest_start - _warm_td(days=WARMUP_CALENDAR_DAYS),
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

        # Point-in-time universe: multi-stock tests only trade a stock while it
        # was actually in the index (no buying today's winners before they
        # joined), and former members are included where data exists.
        pit = None
        if membership is not None:
            asset_bars, pit = _apply_point_in_time(
                asset_bars,
                list(plan.asset_universe),
                membership,
                plan.backtest_start,
                plan.backtest_end,
            )

        # Compute features once per symbol; the event study, portfolio
        # simulation and cost scenarios all reuse them (features only look
        # back in time, so slicing afterwards changes nothing).
        from app.services.features import enrich_ohlcv

        asset_bars = {s: enrich_ohlcv(f.sort_index()) for s, f in asset_bars.items()}
        if FeatureName.SECTOR_REL_RETURN_20D in set(plan.required_features) or any(
            c.feature == FeatureName.SECTOR_REL_RETURN_20D for c in plan.entry_rules.conditions
        ):
            from app.services.features import add_sector_relative_returns
            from app.services.universe import get_sector_map as _sectors

            asset_bars = add_sector_relative_returns(asset_bars, _sectors())
        if benchmark_frame is not None and not benchmark_frame.empty:
            from app.services.beta import add_beta_column

            asset_bars = add_beta_column(asset_bars, benchmark_frame["close"])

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

        # Attach discovery / validation / final-holdout windows to every plan
        # (single-asset portfolio plans included) so each idea gets an
        # out-of-sample check and an untouched holdout.
        if working_plan.in_sample_end is None:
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
                cost_model=working_plan.cost_model,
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
            hold = max(int(working_plan.exit_rules.holding_period_days), 1)
            analysis_trades = primary_horizon_trades(trades, hold)
            if equity_curve:
                base = backtest_result_metrics(_pf_trades, equity_curve)
                metrics = aggregate_event_metrics(
                    analysis_trades, equity_curve_metrics=base
                ).model_copy(
                    update={
                        "primary_horizon_days": metrics.primary_horizon_days,
                        "horizon_breakdown": metrics.horizon_breakdown,
                        **cost_summary(
                            analysis_trades,
                            working_plan.transaction_cost_bps,
                            working_plan.cost_model,
                        ),
                        "excess_path": (metrics.model_extra or {}).get("excess_path"),
                    }
                )
            curve_trades = _pf_trades
        else:
            trades, equity_curve = run_backtest(
                working_plan,
                asset_bars,
                benchmark_frame=benchmark_frame,
            )
            curve_trades = trades
            trades = attach_event_matched_excess(trades, benchmark_frame)
            analysis_trades = trades
            base = backtest_result_metrics(trades, equity_curve)
            metrics = aggregate_event_metrics(trades, equity_curve_metrics=base)

        if working_plan.in_sample_end and working_plan.out_of_sample_start:
            is_trades = [
                t
                for t in analysis_trades
                if (t.signal_date or t.entry_date) <= working_plan.in_sample_end
            ]
            oos_trades = [
                t
                for t in analysis_trades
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
                for t in analysis_trades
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

        from app.services.robustness import analyze_robustness
        from app.services.sector_comparison import compare_with_sector
        from app.services.universe import get_sector_map, load_universe

        robust = analyze_robustness(
            analysis_trades,
            benchmark_frame,
            start=working_plan.backtest_start,
            end=working_plan.backtest_end,
            sectors=get_sector_map(),
        )
        try:
            survivorship = bool(load_universe().get("survivorship_biased", True))
        except (FileNotFoundError, ValueError):
            survivorship = True
        if pit is not None:
            # Membership is point-in-time; residual bias = member-days we have no
            # prices for (mostly acquired or bankrupt companies).
            survivorship = pit["member_day_coverage"] < 0.995
        metrics = metrics.model_copy(
            update={
                "sector_breakdown": robust["sector_breakdown"] or None,
                "sector_comparison": compare_with_sector(
                    analysis_trades, asset_bars, get_sector_map()
                ),
                "universe_survivorship_biased": survivorship,
                "point_in_time_universe": pit,
                "rolling_windows": robust["rolling_windows"],
                "regime_breakdown": robust["regime_breakdown"],
                "robustness_summary": robust["robustness_summary"],
                **_return_distribution(equity_curve),
            }
        )

        from app.services.transaction_costs import apply_transaction_cost_scenarios
        from app.services.signal_vs_strategy import signal_vs_strategy_assessment

        scenario_metrics = None
        if equity_curve:
            scenario_metrics = _cost_scenario_metrics(
                working_plan, asset_bars, curve_trades, benchmark_frame
            )
        betas = [t.hedge_beta for t in curve_trades if t.hedge_beta is not None]
        if any(t.side == "SHORT" for t in curve_trades):
            from app.services.transaction_costs import SHORT_BORROW_BPS_PER_YEAR

            metrics = metrics.model_copy(
                update={"short_borrow_bps_per_year": SHORT_BORROW_BPS_PER_YEAR}
            )
        metrics = metrics.model_copy(
            update={
                "hedge_method": "beta" if betas else "dollar",
                "mean_hedge_beta": float(sum(betas) / len(betas)) if betas else None,
                "methodology_version": METHODOLOGY_VERSION,
                "total_trade_count": len(trades),
                "stored_trade_count": min(len(trades), MAX_STORED_TRADES),
            }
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
                # Large universes can produce tens of thousands of events; store
                # the most recent ones (metrics cover all of them).
                trades=[
                    t.model_dump(mode="json")
                    for t in sorted(result.trades, key=lambda t: t.entry_date)[
                        -MAX_STORED_TRADES:
                    ]
                ],
                equity_curve=[e.model_dump(mode="json") for e in result.equity_curve],
                config_snapshot=result.config_snapshot,
            )
        )
        await session.flush()
