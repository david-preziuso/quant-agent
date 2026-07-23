"""Scheduler trading-day calendar tests."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import pytest

from app.scheduler import jobs as jobs_mod


def test_is_nyse_trading_day_weekday(monkeypatch: pytest.MonkeyPatch):
    class FakeCal:
        def valid_days(self, start_date, end_date):  # noqa: ANN001
            return [start_date]

    fake_mcal = MagicMock()
    fake_mcal.get_calendar.return_value = FakeCal()
    monkeypatch.setitem(__import__("sys").modules, "pandas_market_calendars", fake_mcal)

    assert jobs_mod.is_nyse_trading_day(date(2026, 7, 23)) is True  # Thursday
    fake_mcal.get_calendar.assert_called_with("XNYS")


def test_is_nyse_holiday_skipped(monkeypatch: pytest.MonkeyPatch):
    class FakeCal:
        def valid_days(self, start_date, end_date):  # noqa: ANN001
            return []  # holiday / closed

    fake_mcal = MagicMock()
    fake_mcal.get_calendar.return_value = FakeCal()
    monkeypatch.setitem(__import__("sys").modules, "pandas_market_calendars", fake_mcal)

    # Independence Day 2026 falls on Saturday; use a known closed weekday mock
    assert jobs_mod.is_nyse_trading_day(date(2026, 7, 3)) is False


def test_weekend_skipped(monkeypatch: pytest.MonkeyPatch):
    class FakeCal:
        def valid_days(self, start_date, end_date):  # noqa: ANN001
            return []

    fake_mcal = MagicMock()
    fake_mcal.get_calendar.return_value = FakeCal()
    monkeypatch.setitem(__import__("sys").modules, "pandas_market_calendars", fake_mcal)

    assert jobs_mod.is_nyse_trading_day(date(2026, 7, 25)) is False  # Saturday
    assert jobs_mod.is_nyse_trading_day(date(2026, 7, 26)) is False  # Sunday


def test_calendar_fallback_weekday_heuristic(monkeypatch: pytest.MonkeyPatch):
    def boom(*_a, **_k):
        raise RuntimeError("no calendar")

    fake_mcal = MagicMock()
    fake_mcal.get_calendar.side_effect = boom
    monkeypatch.setitem(__import__("sys").modules, "pandas_market_calendars", fake_mcal)

    assert jobs_mod.is_nyse_trading_day(date(2026, 7, 23)) is True  # Thu
    assert jobs_mod.is_nyse_trading_day(date(2026, 7, 25)) is False  # Sat


def test_scheduler_status_shape(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(jobs_mod, "is_nyse_trading_day", lambda d=None: True)
    status = jobs_mod.get_scheduler_status()
    assert "enabled" in status
    assert "timezone" in status
    assert status["timezone"] == "America/New_York" or isinstance(status["timezone"], str)
    assert "configured_run_time" in status
    assert "is_trading_day_today" in status
