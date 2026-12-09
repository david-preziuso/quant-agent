"""Point-in-time S&P 500 membership (survivorship-bias control)."""

from __future__ import annotations

import importlib.util
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.agents.backtesting.agent import _apply_point_in_time, _expand_index_universe
from app.agents.backtesting.engine import INDEX_MEMBER_COLUMN, rules_mask
from app.schemas.domain import ConditionOperator, FeatureName, SignalCondition
from app.services.market_data import sync_bars
from app.services.universe import Membership
from tests.test_bar_sync import FakeProvider, _utc, session  # noqa: F401


def _refresh_module():
    path = Path(__file__).resolve().parents[1] / "scripts" / "refresh_sp500.py"
    spec = importlib.util.spec_from_file_location("refresh_sp500", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CHANGES_WIKI = """intro
{| class="wikitable sortable" id="changes"
|-
! Effective Date
|-
! Ticker || Security || Ticker || Security
|-
|June 1, 2020
|NEW
|[[New Co]]
|OLD
|[[Old Co]]
|Market cap changes.
|<ref>x</ref>
|-
|| March 2, 2015
|| OLD
|| [[Old Co]]
|| GONE
|| [[Gone Co]]
|| Acquired.
|| <ref/>
|-
|| January 5, 2012
|| REN
|| [[Renamed Co]]
|| 
|| 
|| Spin-off.
|| <ref/>
|}
"""


def test_changes_table_rebuilds_membership_intervals():
    mod = _refresh_module()
    changes = mod.parse_changes(CHANGES_WIKI)
    assert [(c["added"], c["removed"]) for c in changes] == [
        ("NEW", "OLD"),
        ("OLD", "GONE"),
        ("REN", None),
    ]
    members = [
        {"symbol": "NEW", "date_added": "2020-06-01"},
        {"symbol": "KEEP", "date_added": "1990-01-01"},
    ]
    intervals, unresolved = mod.build_intervals(members, changes)
    assert intervals["OLD"] == [["2015-03-02", "2020-06-01"]]
    assert intervals["GONE"] == [[None, "2015-03-02"]]
    assert intervals["NEW"] == [["2020-06-01", None]]
    assert intervals["KEEP"] == [["1990-01-01", None]]
    assert unresolved == ["REN"]  # added, never removed, not current: a rename


def _membership():
    return Membership(
        {
            "OLD": [(date(2015, 3, 2), date(2020, 6, 1))],
            "NEW": [(date(2020, 6, 1), None)],
            "KEEP": [(None, None)],
        }
    )


def test_membership_queries():
    m = _membership()
    assert m.is_member("OLD", date(2018, 1, 1))
    assert not m.is_member("OLD", date(2020, 6, 1))  # end is exclusive
    assert not m.is_member("NEW", date(2019, 1, 1))
    assert m.members_between(date(2010, 1, 1), date(2014, 12, 31)) == ["KEEP"]
    assert m.members_between(date(2016, 1, 1), date(2021, 1, 1)) == ["KEEP", "NEW", "OLD"]
    idx = pd.bdate_range("2020-05-28", "2020-06-03")
    assert m.mask("NEW", idx).tolist() == [False, False, True, True, True]


def test_signals_suppressed_outside_membership():
    frame = pd.DataFrame(
        {"return_5d": [-0.2, -0.2, -0.2], INDEX_MEMBER_COLUMN: [False, True, True]}
    )
    cond = [SignalCondition(feature=FeatureName.RETURN_5D, operator=ConditionOperator.LT, value=-0.1)]
    assert rules_mask(frame, cond, "AND").tolist() == [False, True, True]
    assert rules_mask(frame.drop(columns=[INDEX_MEMBER_COLUMN]), cond, "AND").all()


class _Plan:
    def __init__(self, universe):
        self.asset_universe = universe
        self.backtest_start = date(2016, 1, 1)
        self.backtest_end = date(2024, 1, 1)

    def model_copy(self, update):
        p = _Plan(update["asset_universe"])
        return p


def test_index_wide_plans_gain_former_members_only():
    m = _membership()
    expanded = _expand_index_universe(_Plan(["NEW", "KEEP"]), m)
    assert expanded.asset_universe == ["NEW", "KEEP", "OLD"]
    sector_like = _Plan(["KEEP"] + [f"X{i}" for i in range(5)])
    assert _expand_index_universe(sector_like, m) is sector_like  # not index-wide


def test_point_in_time_tagging_and_coverage():
    m = _membership()
    days = pd.bdate_range("2019-01-01", "2021-12-31")
    bars = {
        "NEW": pd.DataFrame({"close": np.ones(len(days))}, index=days),
        "KEEP": pd.DataFrame({"close": np.ones(len(days))}, index=days),
        # OLD has no price data (acquired / delisted)
    }
    tagged, pit = _apply_point_in_time(
        bars, ["NEW", "KEEP", "OLD"], m, date(2019, 1, 1), date(2021, 12, 31)
    )
    assert not tagged["NEW"].loc["2019-06-03", INDEX_MEMBER_COLUMN]
    assert tagged["NEW"].loc["2021-06-01", INDEX_MEMBER_COLUMN]
    assert tagged["KEEP"][INDEX_MEMBER_COLUMN].all()
    assert pit["members_in_window"] == 3
    assert pit["former_members_in_window"] == 1
    assert pit["former_members_with_data"] == 0
    assert 0.5 < pit["member_day_coverage"] < 1.0


class _ProviderWithDelisted(FakeProvider):
    def __call__(self, tickers, start, end):
        self.calls.append((tuple(tickers), start, end))
        live = [t for t in tickers if t in self.close]
        if not live:
            return pd.DataFrame()
        frame = FakeProvider.__call__(self, live, start, end)
        self.calls.pop()
        return frame


@pytest.mark.asyncio
async def test_delisted_ticker_not_requested_again(session):  # noqa: F811
    provider = _ProviderWithDelisted()
    kw = dict(start=date(2023, 1, 2), end=date(2024, 6, 28), downloader=provider)
    first = await sync_bars(session, ["AAA", "DEAD"], now=_utc(2024, 7, 1), **kw)
    assert first["DEAD"] == "failed"
    second = await sync_bars(session, ["AAA", "DEAD"], now=_utc(2024, 7, 5), **kw)
    assert second["DEAD"] == "unavailable"
    assert all("DEAD" not in c[0] for c in provider.calls[1:])
    # After the retry window it is checked again.
    third = await sync_bars(session, ["AAA", "DEAD"], now=_utc(2024, 8, 15), **kw)
    assert third["DEAD"] == "failed"


@pytest.mark.asyncio
async def test_provider_outage_is_not_cached_as_delisted(session):  # noqa: F811
    provider = _ProviderWithDelisted()
    provider.fail = True
    kw = dict(start=date(2023, 1, 2), end=date(2024, 6, 28), downloader=provider)
    await sync_bars(session, ["AAA"], now=_utc(2024, 7, 1), **kw)
    provider.fail = False
    again = await sync_bars(session, ["AAA"], now=_utc(2024, 7, 2), **kw)
    assert again["AAA"] == "full"


def test_index_stock_never_a_member_in_the_window_is_never_tradable():
    import numpy as np
    import pandas as pd

    from app.agents.backtesting.agent import _apply_point_in_time
    from app.agents.backtesting.engine import INDEX_MEMBER_COLUMN
    from app.services.universe import Membership

    days = pd.bdate_range("2015-01-01", periods=30)
    frame = pd.DataFrame({"close": np.linspace(10, 12, 30)}, index=days)
    membership = Membership({"GONE": [(None, date(2011, 7, 5))], "HERE": [(None, None)]})
    tagged, summary = _apply_point_in_time(
        {"GONE": frame, "HERE": frame, "SPY": frame}, ["GONE", "HERE", "SPY"],
        membership, days[0].date(), days[-1].date(),
    )
    assert not tagged["GONE"][INDEX_MEMBER_COLUMN].any()
    assert tagged["HERE"][INDEX_MEMBER_COLUMN].all()
    assert INDEX_MEMBER_COLUMN not in tagged["SPY"].columns  # not an index stock
    assert summary["members_in_window"] == 1
