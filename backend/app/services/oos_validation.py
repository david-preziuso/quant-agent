"""Chronological in-sample / out-of-sample validation helpers (no look-ahead)."""

from __future__ import annotations

from datetime import date, timedelta

from app.schemas.domain import ResearchPlan, ValidationStage, WalkForwardConfig


def chronological_split(
    start: date,
    end: date,
    *,
    train_fraction: float = 0.7,
) -> tuple[date, date]:
    """
    Split [start, end] into discovery/in-sample and out-of-sample windows.

    Returns (in_sample_end, out_of_sample_start) with no overlap:
    in-sample uses dates <= in_sample_end;
    OOS uses dates >= out_of_sample_start = in_sample_end + 1 day.
    """
    if end <= start:
        return start, end
    span = (end - start).days
    train_days = max(1, int(span * train_fraction))
    in_sample_end = start + timedelta(days=train_days)
    if in_sample_end >= end:
        in_sample_end = end - timedelta(days=1)
    oos_start = in_sample_end + timedelta(days=1)
    if oos_start > end:
        oos_start = end
    return in_sample_end, oos_start


def apply_oos_split_to_plan(
    plan: ResearchPlan,
    *,
    train_fraction: float = 0.7,
    stage: ValidationStage = ValidationStage.OUT_OF_SAMPLE,
) -> ResearchPlan:
    """Freeze hypothesis parameters; attach chronological split metadata."""
    in_end, oos_start = chronological_split(
        plan.backtest_start, plan.backtest_end, train_fraction=train_fraction
    )
    wf = plan.walk_forward or WalkForwardConfig(enabled=False)
    return plan.model_copy(
        update={
            "in_sample_end": in_end,
            "out_of_sample_start": oos_start,
            "validation_stage": stage,
            "walk_forward": wf.model_copy(update={"enabled": False}),
        }
    )


def windows_do_not_overlap(in_sample_end: date, out_of_sample_start: date) -> bool:
    return out_of_sample_start > in_sample_end


def signal_uses_only_past_info(
    *,
    signal_date: date,
    feature_as_of: date,
) -> bool:
    """Features for a signal must be known as of the signal date (no future)."""
    return feature_as_of <= signal_date
