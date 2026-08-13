"""Chronological discovery / validation / final-holdout helpers (no look-ahead)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.schemas.domain import ResearchPlan, ValidationStage, WalkForwardConfig


def chronological_split(
    start: date,
    end: date,
    *,
    train_fraction: float = 0.7,
) -> tuple[date, date]:
    """
    Split [start, end] into discovery/in-sample and out-of-sample windows.

    Returns (in_sample_end, out_of_sample_start) with no overlap.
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


def three_period_split(
    start: date,
    end: date,
    *,
    discovery_frac: float = 0.5,
    validation_frac: float = 0.25,
) -> dict[str, date] | None:
    """
    Split into discovery / validation / final holdout.

    Returns None when history is too short for three clean periods.
    """
    if end <= start:
        return None
    span = (end - start).days
    if span < 90:
        return None
    d_end = start + timedelta(days=max(1, int(span * discovery_frac)))
    v_end = d_end + timedelta(days=max(1, int(span * validation_frac)))
    if d_end >= end - timedelta(days=14) or v_end >= end - timedelta(days=7):
        return None
    return {
        "discoveryStart": start,
        "discoveryEnd": d_end,
        "validationStart": d_end + timedelta(days=1),
        "validationEnd": v_end,
        "finalHoldoutStart": v_end + timedelta(days=1),
        "finalHoldoutEnd": end,
    }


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


def apply_three_period_to_plan(plan: ResearchPlan) -> ResearchPlan:
    """Attach discovery/validation/holdout windows when history allows."""
    periods = three_period_split(plan.backtest_start, plan.backtest_end)
    if periods is None:
        return apply_oos_split_to_plan(plan)
    return plan.model_copy(
        update={
            "in_sample_end": periods["discoveryEnd"],
            "out_of_sample_start": periods["validationStart"],
            "period_exposure": {
                **{k: v.isoformat() for k, v in periods.items()},
                "periodsAlreadyObservedByAgent": "",
            },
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


def mark_period_observed(
    exposure: dict[str, Any] | None,
    period_key: str,
) -> dict[str, Any]:
    """Record that the agent has inspected a period (cannot be fresh OOS later)."""
    exp = dict(exposure or {})
    seen = [
        p.strip()
        for p in str(exp.get("periodsAlreadyObservedByAgent") or "").split(",")
        if p.strip()
    ]
    if period_key not in seen:
        seen.append(period_key)
    exp["periodsAlreadyObservedByAgent"] = ",".join(seen)
    return exp


def period_already_observed(exposure: dict[str, Any] | None, period_key: str) -> bool:
    seen = str((exposure or {}).get("periodsAlreadyObservedByAgent") or "")
    return period_key in {p.strip() for p in seen.split(",") if p.strip()}


def next_unseen_validation_window(
    plan: ResearchPlan,
    ancestor_exposure: dict[str, Any] | None,
) -> tuple[date | None, date | None]:
    """
    For descendants: do not reuse an already-observed validation window as fresh OOS.

    If validation was already observed, advance to final holdout if available and unseen.
    """
    exposure = ancestor_exposure or {}
    if period_already_observed(exposure, "validation"):
        hold_start = exposure.get("finalHoldoutStart")
        hold_end = exposure.get("finalHoldoutEnd")
        if hold_start and hold_end and not period_already_observed(exposure, "final_holdout"):
            return date.fromisoformat(str(hold_start)), date.fromisoformat(str(hold_end))
        return None, None
    if plan.out_of_sample_start and plan.backtest_end:
        return plan.out_of_sample_start, plan.backtest_end
    return None, None


def discovery_precedes_validation(periods: dict[str, date]) -> bool:
    return periods["discoveryEnd"] < periods["validationStart"]


def validation_precedes_holdout(periods: dict[str, date]) -> bool:
    return periods["validationEnd"] < periods["finalHoldoutStart"]
