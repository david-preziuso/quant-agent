"""Structural experiment equivalence for idempotent follow-ups."""

from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import UUID

from app.schemas.domain import Hypothesis, HypothesisType


PENDING_MEMORY_STATES = frozenset(
    {
        "FOLLOW_UP_CREATED",
        "PROPOSED",
        "QUEUED",
        "RUNNING",
        "PENDING",
        "GENERATED",
        "ADVANCED_TO_BACKTESTING",
    }
)

COMPLETED_ZERO_EVENTS = "COMPLETED_ZERO_EVENTS"
ZERO_EVENTS_AFTER_EXECUTION = "ZERO_EVENTS_AFTER_EXECUTION"


def experiment_fingerprint(
    *,
    follow_up_kind: str | None,
    hypothesis_family: str | HypothesisType,
    signal_conditions: list[dict[str, Any]] | None,
    holding_period: int | None,
    horizons: list[int] | None,
    expand_universe: bool,
    validation_stage: str | None,
    prior_hypothesis_id: str | UUID | None,
    side: str = "LONG",
) -> str:
    """Stable structural fingerprint — not title-based."""
    family = (
        hypothesis_family.value
        if isinstance(hypothesis_family, HypothesisType)
        else str(hypothesis_family or "")
    )
    conds = signal_conditions or []
    normalized = sorted(
        [
            {
                "feature": c.get("feature"),
                "operator": c.get("operator"),
                "value": c.get("value"),
                "value_high": c.get("value_high"),
            }
            for c in conds
        ],
        key=lambda x: json.dumps(x, sort_keys=True),
    )
    payload = {
        "kind": follow_up_kind or "GENERIC",
        "family": family,
        "conditions": normalized,
        "holding_period": int(holding_period or 0),
        "horizons": sorted(int(h) for h in (horizons or [])),
        "expand_universe": bool(expand_universe),
        "validation_stage": validation_stage or "",
        "prior": str(prior_hypothesis_id) if prior_hypothesis_id else "",
    }
    if side != "LONG":
        # Added only for shorts so existing long fingerprints are unchanged.
        payload["side"] = side
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def fingerprint_from_hypothesis(
    hyp: Hypothesis,
    *,
    follow_up_kind: str | None = None,
    expand_universe: bool = False,
    validation_stage: str | None = None,
    prior_hypothesis_id: str | UUID | None = None,
    horizons: list[int] | None = None,
) -> str:
    return experiment_fingerprint(
        follow_up_kind=follow_up_kind,
        hypothesis_family=hyp.hypothesis_type,
        signal_conditions=[c.model_dump(mode="json") for c in hyp.signal_conditions],
        holding_period=hyp.holding_period,
        horizons=horizons,
        expand_universe=expand_universe,
        validation_stage=validation_stage,
        prior_hypothesis_id=prior_hypothesis_id,
        side=hyp.side,
    )


def tested_rule(payload: dict[str, Any] | None) -> tuple | None:
    """What a hypothesis actually backtests: entry conditions, side, holding
    period and the stocks it runs on. Two hypotheses with the same tested rule
    produce the same result whatever their titles or statements say.

    None when the payload has no signal conditions (nothing comparable).
    """
    p = payload or {}
    conditions = p.get("signal_conditions")
    if not conditions:
        return None
    return (
        p.get("side") or "LONG",
        int(p.get("holding_period") or 0),
        frozenset(
            (c.get("feature"), c.get("operator"), c.get("value"), c.get("value_high"))
            for c in conditions
        ),
        frozenset(str(s).upper() for s in p.get("asset_universe") or []),
    )


def same_tested_rule(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool | None:
    """True/False when both rules are known; None when either is not."""
    ra, rb = tested_rule(a), tested_rule(b)
    if ra is None or rb is None:
        return None
    return ra == rb


def fingerprints_equivalent(a: str | None, b: str | None) -> bool:
    return bool(a) and bool(b) and a == b


def is_pending_memory_state(classification: str | None) -> bool:
    if not classification:
        return False
    return classification.upper() in PENDING_MEMORY_STATES


def is_executed_zero_events(
    *,
    classification: str | None,
    n_trades: int,
    has_backtest: bool,
) -> bool:
    if classification == COMPLETED_ZERO_EVENTS or classification == ZERO_EVENTS_AFTER_EXECUTION:
        return True
    return has_backtest and n_trades == 0
