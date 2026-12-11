"""Same-run follow-up materialization — close the autonomous research loop."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import HypothesisRecord, ResearchRecommendation
from app.logging_config import get_logger
from app.schemas.domain import (
    ExperimentMode,
    Hypothesis,
    RecommendationStatus,
    ValidationStage,
)
from app.services.brief.recommendations import recommendation_from_row
from app.services.experiment_equivalence import experiment_fingerprint, fingerprints_equivalent
from app.services.followup import queue as queue_svc
from app.services.followup.child_hypothesis import (
    NO_CHANGE_FROM_PARENT,
    build_child_hypothesis_from_recommendation,
    replays_parent,
)
from app.services.followup.selection_runner import select_and_queue_followups
from app.services.universe import get_universe_symbols, sector_universe

logger = get_logger(__name__)


async def _existing_fingerprints(
    session: AsyncSession,
    *,
    research_run_id: UUID,
) -> set[str]:
    """Fingerprints that already have real execution progress (not merely proposed)."""
    found: set[str] = set()
    rows = (
        await session.execute(
            select(HypothesisRecord.payload).where(
                HypothesisRecord.research_run_id == research_run_id
            )
        )
    ).scalars().all()
    for payload in rows:
        if not isinstance(payload, dict):
            continue
        spec = payload.get("experiment_spec") or {}
        fp = spec.get("experiment_fingerprint") if isinstance(spec, dict) else None
        if fp:
            found.add(str(fp))
    # Only block on recommendations that already spawned a child or are actively executing.
    recs = (
        await session.execute(
            select(ResearchRecommendation.payload, ResearchRecommendation.child_hypothesis_id)
        )
    ).all()
    for payload, child_id in recs:
        if not isinstance(payload, dict):
            continue
        spec = payload.get("experiment_spec") or {}
        if not isinstance(spec, dict):
            continue
        fp = spec.get("experiment_fingerprint")
        if not fp:
            continue
        status = str(payload.get("execution_status") or "").upper()
        if status == "FAILED":
            continue  # its run died before the experiment was evaluated
        if child_id is not None or status in {"RUNNING", "COMPLETED"}:
            found.add(str(fp))
    return found


def experiment_spec_from_recommendation_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    payload = payload or {}
    spec = payload.get("experiment_spec") or {}
    return dict(spec) if isinstance(spec, dict) else {}


def widen_single_stock_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Test a one-stock follow-up across the stock's sector instead.

    Also applies to specs stored by earlier runs. The experiment fingerprint
    does not depend on the asset list, so duplicate detection is unchanged.
    """
    assets = spec.get("asset_universe") or []
    widened = sector_universe(assets[0]) if len(assets) == 1 else None
    if not widened:
        return spec
    universe, _ = widened
    return {
        **spec,
        "asset_universe": universe,
        "experiment_universe": universe,
        "experiment_mode": ExperimentMode.EVENT_STUDY.value,
        "representative_asset": None,
        "widened_from_symbol": assets[0],
    }


def build_experiment_spec(
    *,
    follow_up_kind: str | None,
    parent: Hypothesis,
    expand_universe: bool,
    multi_horizon: bool,
    validation_stage: str | None,
    universe_symbols: list[str],
    prior_hypothesis_id: str | None,
    prior_title: str | None,
    prior_symbol: str | None,
    prior_classification: str | None,
    similarity: float | None,
    unresolved_reason: str | None,
) -> dict[str, Any]:
    """Deterministic structured experiment design for executable follow-ups."""
    horizons = [1, 3, 5, 10] if multi_horizon else [int(parent.holding_period)]
    assets = (
        list(dict.fromkeys([*(s.upper() for s in universe_symbols)]))
        if expand_universe
        else list(parent.asset_universe)
    )
    stage = validation_stage or (
        ValidationStage.OUT_OF_SAMPLE.value
        if follow_up_kind == "ROBUSTNESS_OOS"
        else ValidationStage.DISCOVERY.value
    )
    mode = (
        ExperimentMode.EVENT_STUDY.value
        if expand_universe or len(assets) >= 5
        else ExperimentMode.PORTFOLIO.value
    )
    return {
        "hypothesis_family": parent.hypothesis_type.value,
        "experiment_type": follow_up_kind or "GENERIC",
        "experiment_mode": mode,
        "source_hypothesis_id": str(parent.hypothesis_id),
        "prior_hypothesis_id": prior_hypothesis_id,
        "prior_title": prior_title,
        "prior_symbol": prior_symbol,
        "prior_classification": prior_classification,
        "similarity_score": similarity,
        "unresolved_reason": unresolved_reason,
        "current_symbol": parent.asset_universe[0] if parent.asset_universe else None,
        "origin_hypothesis_symbol": parent.asset_universe[0] if parent.asset_universe else None,
        "matched_prior_symbol": prior_symbol,
        "asset_universe": assets,
        "experiment_universe": assets,
        "representative_asset": None if mode == ExperimentMode.EVENT_STUDY.value else (
            parent.asset_universe[0] if parent.asset_universe else None
        ),
        "signal_conditions": [c.model_dump(mode="json") for c in parent.signal_conditions],
        "holding_period": int(parent.holding_period),
        "horizons": horizons,
        "benchmark": parent.benchmark or "SPY",
        "validation_stage": stage,
        "follow_up_depth": int(parent.research_generation or 0) + 1,
        "expand_universe": expand_universe,
        "multi_horizon": multi_horizon,
        "experiment_fingerprint": experiment_fingerprint(
            follow_up_kind=follow_up_kind,
            hypothesis_family=parent.hypothesis_type,
            signal_conditions=[c.model_dump(mode="json") for c in parent.signal_conditions],
            holding_period=parent.holding_period,
            horizons=horizons,
            expand_universe=expand_universe,
            validation_stage=stage,
            prior_hypothesis_id=prior_hypothesis_id,
            side=parent.side,
        ),
    }


async def materialize_same_run_followups(
    session: AsyncSession,
    *,
    research_run_id: UUID,
    parent_hypotheses: list[Hypothesis],
) -> dict[str, Any]:
    """
    Queue newly proposed follow-ups and convert eligible QUEUED items into
    child hypotheses for execution in the *current* research run.
    """
    settings = get_settings()
    if not settings.autonomous_followups_enabled:
        return {
            "child_hypotheses": [],
            "queue_ids": [],
            "started": 0,
            "failed": 0,
            "queued": 0,
            "skipped_reason": "AUTONOMOUS_FOLLOWUPS_DISABLED",
        }

    await select_and_queue_followups(session, research_run_id)

    limit = settings.max_followups_per_daily_run
    eligible = await queue_svc.list_eligible_queued(session, limit=limit)
    parent_ids = {h.hypothesis_id for h in parent_hypotheses}
    parent_by_id = {h.hypothesis_id: h for h in parent_hypotheses}

    prioritized = [
        row for row in eligible if row.parent_hypothesis_id in parent_ids
    ] + [row for row in eligible if row.parent_hypothesis_id not in parent_ids]
    prioritized = prioritized[:limit]

    children: list[dict[str, Any]] = []
    queue_ids: list[str] = []
    started = failed = skipped_duplicate = 0
    universe = get_universe_symbols()
    known_fps = await _existing_fingerprints(session, research_run_id=research_run_id)

    for row in prioritized:
        try:
            rec = await session.get(ResearchRecommendation, row.recommendation_id)
            if rec is None or row.parent_hypothesis_id is None:
                await queue_svc.mark_failed(session, row, "Missing recommendation or parent")
                failed += 1
                continue

            parent = parent_by_id.get(row.parent_hypothesis_id)
            if parent is None:
                parent_row = await session.get(HypothesisRecord, row.parent_hypothesis_id)
                if parent_row is None or not parent_row.payload:
                    await queue_svc.mark_failed(session, row, "Parent hypothesis missing")
                    failed += 1
                    continue
                parent = Hypothesis.model_validate(parent_row.payload)

            if int(parent.research_generation or 0) + 1 > settings.max_research_generation_depth:
                row.status = "DEFERRED"
                rec.status = "DEFERRED"
                rec.deferred_reason = "MAX_RESEARCH_DEPTH_REACHED"
                await session.flush()
                continue

            domain_rec = recommendation_from_row(rec)
            child = build_child_hypothesis_from_recommendation(
                recommendation=domain_rec,
                parent=parent,
                universe_symbols=universe,
            )

            spec = experiment_spec_from_recommendation_payload(rec.payload)
            if not spec:
                payload = rec.payload or {}
                grounded = dict(rec.grounded_metrics or {})
                change = (rec.proposed_change or "").lower()
                spec = build_experiment_spec(
                    follow_up_kind=str(payload.get("follow_up_kind") or "") or None,
                    parent=parent,
                    expand_universe=(
                        "cross-sectional" in change or "universe" in change or "expand" in change
                    ),
                    multi_horizon=("1-" in change or "multi-horizon" in change or "10-day" in change),
                    validation_stage=payload.get("validation_stage"),
                    universe_symbols=universe,
                    prior_hypothesis_id=(
                        str(payload.get("prior_hypothesis_id"))
                        if payload.get("prior_hypothesis_id")
                        else None
                    ),
                    prior_title=payload.get("prior_title"),
                    prior_symbol=payload.get("prior_symbol"),
                    prior_classification=rec.source_classification,
                    similarity=grounded.get("similarity_score"),
                    unresolved_reason=payload.get("unresolved_reason"),
                )

            spec = widen_single_stock_spec(spec)
            fp = str(spec.get("experiment_fingerprint") or "")
            if fp and any(fingerprints_equivalent(fp, existing) for existing in known_fps):
                row.status = "DEFERRED"
                rec.status = "DEFERRED"
                rec.deferred_reason = "EQUIVALENT_FOLLOW_UP_EXISTS"
                payload = dict(rec.payload or {})
                payload["execution_status"] = "DUPLICATE"
                payload["experiment_spec"] = spec
                rec.payload = payload
                await session.flush()
                skipped_duplicate += 1
                logger.info(
                    "same_run_followup_skipped_duplicate_fingerprint",
                    fingerprint=fp,
                    queue_item_id=str(row.id),
                )
                continue
            if fp:
                known_fps.add(fp)

            if not child.signal_conditions:
                await queue_svc.mark_failed(session, row, "Missing signal conditions")
                failed += 1
                continue

            # Apply universe / horizons from structured spec
            if spec.get("asset_universe"):
                child = child.model_copy(update={"asset_universe": list(spec["asset_universe"])})

            if replays_parent(child, parent, spec):
                row.status = "DEFERRED"
                rec.status = "DEFERRED"
                rec.deferred_reason = NO_CHANGE_FROM_PARENT
                await session.flush()
                skipped_duplicate += 1
                logger.info(
                    "followup_skipped_replays_parent",
                    queue_item_id=str(row.id),
                    parent_hypothesis_id=str(parent.hypothesis_id),
                    title=child.title,
                )
                continue

            child_dump = child.model_dump(mode="json")
            child_dump["research_type"] = "FOLLOW_UP"
            child_dump["recommendation_id"] = str(rec.id)
            child_dump["queue_item_id"] = str(row.id)
            child_dump["experiment_spec"] = spec
            child_dump["selection_reason"] = rec.selection_reason or "SAME_RUN_AUTONOMOUS"
            child_dump["lineage"] = {
                "current_hypothesis_id": str(parent.hypothesis_id),
                "current_symbol": spec.get("current_symbol") or spec.get("origin_hypothesis_symbol"),
                "origin_hypothesis_symbol": spec.get("origin_hypothesis_symbol")
                or spec.get("current_symbol"),
                "matched_prior_id": spec.get("prior_hypothesis_id"),
                "matched_prior_title": spec.get("prior_title"),
                "matched_prior_symbol": spec.get("matched_prior_symbol")
                or spec.get("prior_symbol"),
                "prior_classification": spec.get("prior_classification"),
                "similarity_score": spec.get("similarity_score"),
                "unresolved_reason": spec.get("unresolved_reason"),
                "follow_up_kind": spec.get("experiment_type"),
                "experiment_universe": spec.get("experiment_universe")
                or spec.get("asset_universe"),
                "experiment_mode": spec.get("experiment_mode"),
                "representative_asset": spec.get("representative_asset"),
                "hypothesis_family": spec.get("hypothesis_family")
                or parent.hypothesis_type.value,
            }

            session.add(
                HypothesisRecord(
                    id=child.hypothesis_id,
                    research_run_id=research_run_id,
                    opportunity_id=child.source_opportunity_id,
                    title=child.title,
                    status="GENERATED",
                    confidence=child.confidence,
                    payload=child_dump,
                    parent_hypothesis_id=child.parent_hypothesis_id,
                    root_hypothesis_id=child.root_hypothesis_id,
                    research_generation=child.research_generation,
                )
            )
            await queue_svc.mark_running(
                session,
                row,
                executing_run_id=research_run_id,
                child_hypothesis_id=child.hypothesis_id,
            )
            rec.status = RecommendationStatus.QUEUED.value
            # Persist experiment_spec on recommendation for lineage
            payload = dict(rec.payload or {})
            payload["experiment_spec"] = spec
            payload["execution_status"] = "RUNNING"
            rec.payload = payload
            await session.flush()

            children.append(child_dump)
            queue_ids.append(str(row.id))
            started += 1
        except Exception as exc:  # noqa: BLE001
            logger.exception("same_run_followup_failed", queue_item_id=str(row.id))
            try:
                await queue_svc.mark_failed(session, row, str(exc)[:500])
            except Exception:  # noqa: BLE001
                pass
            failed += 1

    logger.info(
        "same_run_followups_materialized",
        research_run_id=str(research_run_id),
        started=started,
        failed=failed,
        skipped_duplicate=skipped_duplicate,
        children=len(children),
    )
    return {
        "child_hypotheses": children,
        "queue_ids": queue_ids,
        "started": started,
        "failed": failed,
        "queued": started,
        "skipped_duplicate": skipped_duplicate,
        "skipped_reason": None,
    }
