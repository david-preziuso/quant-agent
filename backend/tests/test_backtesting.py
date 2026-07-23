"""Backtesting engine tests with synthetic OHLCV (no network)."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import numpy as np
import pandas as pd
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agents.backtesting.agent import BacktestingAgent
from app.agents.backtesting.engine import (
    evaluate_condition,
    feature_column,
    generate_trades_for_symbol,
    run_backtest,
)
from app.db.models import BacktestResultRecord, Base, HypothesisRecord, ResearchRun
from app.schemas.domain import (
    ConditionOperator,
    EntryRules,
    ExitRules,
    FeatureName,
    HypothesisType,
    ResearchPlan,
    ResearchRunState,
    ResearchTrigger,
    SignalCondition,
)
from app.services.features import enrich_ohlcv
from app.services.metrics import compute_performance_metrics


def _make_ohlcv(
    n: int = 120,
    *,
    start: date | None = None,
    seed: int = 42,
    drift: float = 0.001,
) -> pd.DataFrame:
    start_d = start or date(2024, 1, 2)
    dates = pd.bdate_range(start=start_d, periods=n)
    rng = np.random.default_rng(seed)
    rets = rng.normal(drift, 0.015, size=n)
    close = 100 * np.cumprod(1.0 + rets)
    open_ = np.concatenate([[close[0]], close[:-1]]) * (1.0 + rng.normal(0, 0.001, size=n))
    high = np.maximum(open_, close) * 1.01
    low = np.minimum(open_, close) * 0.99
    volume = rng.integers(1_000_000, 3_000_000, size=n).astype(float)
    return pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "adj_close": close,
        },
        index=pd.Index([d.date() for d in dates], name="trade_date"),
    )


def _synthetic_download(tickers: list[str], start: str, end: str) -> pd.DataFrame:
    start_d = date.fromisoformat(start)
    end_d = date.fromisoformat(end) - timedelta(days=1)
    dates = pd.bdate_range(start=start_d, end=max(end_d, start_d))
    if len(dates) < 60:
        dates = pd.bdate_range(end=end_d, periods=120)
    frames = {}
    rng = np.random.default_rng(11)
    for i, t in enumerate(tickers):
        close = 100 + i * 5 + np.cumsum(rng.normal(0.0005, 0.012, size=len(dates)))
        # Inject a clear momentum burst mid-series so entry rules fire
        mid = len(dates) // 2
        close[mid : mid + 5] = close[mid - 1] * np.cumprod([1.03] * 5)
        volume = rng.integers(1_000_000, 2_500_000, size=len(dates)).astype(float)
        frames[t] = pd.DataFrame(
            {
                "Open": close * 0.995,
                "High": close * 1.01,
                "Low": close * 0.99,
                "Close": close,
                "Adj Close": close,
                "Volume": volume,
            },
            index=dates,
        )
    if len(tickers) == 1:
        return frames[tickers[0]]
    return pd.concat(frames, axis=1)


def test_feature_column_mapping():
    assert feature_column(FeatureName.VOLUME_ZSCORE_30D) == "volume_zscore_30d"
    assert feature_column(FeatureName.RETURN_1D) == "return_1d"
    assert feature_column(FeatureName.PRICE_VS_SMA_20) == "price_vs_sma_20"


def test_evaluate_condition_and_no_lookahead_features():
    df = _make_ohlcv(80)
    enriched = enrich_ohlcv(df)
    # Features at row i must not use future closes
    for i in range(25, 40):
        past = enrich_ohlcv(df.iloc[: i + 1])
        assert np.isclose(
            enriched.iloc[i]["return_5d"],
            past.iloc[-1]["return_5d"],
            equal_nan=True,
        )

    row = enriched.iloc[-1]
    cond = SignalCondition(
        feature=FeatureName.RETURN_1D,
        operator=ConditionOperator.GT,
        value=-1.0,
    )
    assert evaluate_condition(row, cond) is True


def test_generate_trades_enters_next_open():
    """Signal on T → enter at T+1 open; exit after holding_period days."""
    n = 80
    dates = pd.bdate_range(start="2024-01-02", periods=n)
    close = np.full(n, 100.0)
    # Force return_1d > 0.05 on day 40 via a jump into day 40 close
    close[40] = 110.0
    close[41:] = 110.0
    open_ = close.copy()
    open_[41] = 111.0  # entry open day after signal
    # Hold 3 days inclusive: entry idx 41, exit idx 43
    close[43] = 115.0
    df = pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) * 1.01,
            "low": np.minimum(open_, close) * 0.99,
            "close": close,
            "volume": np.full(n, 1_000_000.0),
            "adj_close": close,
        },
        index=pd.Index([d.date() for d in dates], name="trade_date"),
    )

    entry = EntryRules(
        conditions=[
            SignalCondition(
                feature=FeatureName.RETURN_1D,
                operator=ConditionOperator.GT,
                value=0.05,
            )
        ],
        logic="AND",
        side="LONG",
    )
    exit_rules = ExitRules(holding_period_days=3)
    trades = generate_trades_for_symbol(
        "TEST",
        df,
        entry,
        exit_rules,
        transaction_cost_bps=5.0,
    )
    assert len(trades) >= 1
    t = trades[0]
    assert t.entry_date == dates[41].date()
    assert t.exit_date == dates[43].date()
    assert t.entry_price == pytest.approx(111.0)
    assert t.exit_price == pytest.approx(115.0)
    # Gross 115/111 - 1, minus 2 * 5bps
    expected = 115.0 / 111.0 - 1.0 - 2 * 0.0005
    assert t.return_pct == pytest.approx(expected)
    assert t.cost_bps == pytest.approx(10.0)


def test_run_backtest_metrics_and_equity():
    start = date(2024, 1, 2)
    end = date(2024, 6, 28)
    aaa = _make_ohlcv(120, start=start, seed=1, drift=0.002)
    spy = _make_ohlcv(120, start=start, seed=2, drift=0.0005)

    plan = ResearchPlan(
        hypothesis_id=uuid4(),
        asset_universe=["AAA"],
        required_features=[FeatureName.RETURN_5D],
        entry_rules=EntryRules(
            conditions=[
                SignalCondition(
                    feature=FeatureName.RETURN_5D,
                    operator=ConditionOperator.GT,
                    value=0.0,
                )
            ]
        ),
        exit_rules=ExitRules(holding_period_days=5),
        holding_period=5,
        backtest_start=start + timedelta(days=40),
        backtest_end=end,
        benchmark="SPY",
        transaction_cost_bps=5.0,
    )
    trades, curve = run_backtest(plan, {"AAA": aaa}, benchmark_frame=spy)
    metrics = compute_performance_metrics(curve, trades)

    assert len(curve) > 0
    assert metrics.n_trades == len(trades)
    assert isinstance(metrics.total_return, float)
    assert isinstance(metrics.sharpe, float)
    assert isinstance(metrics.max_drawdown, float)
    assert curve[0].equity == pytest.approx(1.0)
    assert curve[0].benchmark_equity == pytest.approx(1.0)


@pytest_asyncio.fixture
async def db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_backtesting_agent_persists(db_session: AsyncSession):
    run = ResearchRun(
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.BACKTESTING.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
    )
    db_session.add(run)
    await db_session.flush()

    hid = uuid4()
    db_session.add(
        HypothesisRecord(
            id=hid,
            research_run_id=run.id,
            title="Momentum",
            status="GENERATED",
            confidence=0.6,
            payload={
                "hypothesis_id": str(hid),
                "title": "Momentum",
                "hypothesis_type": HypothesisType.MOMENTUM.value,
            },
        )
    )
    await db_session.flush()

    end = date.today()
    start = end - timedelta(days=180)
    plan = ResearchPlan(
        hypothesis_id=hid,
        asset_universe=["AAA"],
        required_features=[FeatureName.RETURN_5D],
        entry_rules=EntryRules(
            conditions=[
                SignalCondition(
                    feature=FeatureName.RETURN_5D,
                    operator=ConditionOperator.GT,
                    value=0.0,
                )
            ]
        ),
        exit_rules=ExitRules(holding_period_days=5),
        holding_period=5,
        backtest_start=start,
        backtest_end=end,
        benchmark="SPY",
    )

    agent = BacktestingAgent(downloader=_synthetic_download)
    result = await agent.run(db_session, plan, research_run_id=run.id, persist=True)

    assert result.plan_id == plan.plan_id
    assert result.metrics.n_trades == len(result.trades)
    assert len(result.equity_curve) > 0

    rows = (
        await db_session.execute(
            select(BacktestResultRecord).where(BacktestResultRecord.hypothesis_id == hid)
        )
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].id == result.result_id
    assert "total_return" in rows[0].metrics
