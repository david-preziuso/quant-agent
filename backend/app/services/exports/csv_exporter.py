"""CSV exporter for completed research runs — one row per hypothesis."""

from __future__ import annotations

import csv
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.db.models import (
    BacktestResultRecord,
    EvaluationRecord,
    HypothesisRecord,
    ReportRecord,
    ResearchExport,
    ResearchOpportunityRecord,
    ResearchRun,
)
from app.logging_config import get_logger

logger = get_logger(__name__)

CSV_COLUMNS: list[str] = [
    "run_id",
    "run_date",
    "run_trigger",
    "research_type",
    "research_thread_id",
    "hypothesis_id",
    "parent_hypothesis_id",
    "root_hypothesis_id",
    "research_generation",
    "recommendation_id",
    "queue_item_id",
    "selection_reason",
    "symbol",
    "opportunity_score",
    "opportunity_priority",
    "source_anomalies",
    "hypothesis_title",
    "hypothesis_statement",
    "ai_hypothesis_confidence",
    "pipeline_outcome",
    "duplicate_similarity",
    "duplicate_hypothesis_id",
    "backtest_status",
    "validation_score",
    "classification",
    "total_return",
    "cagr",
    "sharpe_ratio",
    "sortino_ratio",
    "max_drawdown",
    "win_rate",
    "trade_count",
    "average_trade_return",
    "volatility",
    "benchmark_return",
    "excess_return",
    "critic_strengths",
    "critic_weaknesses",
    "risk_flags",
    "recommended_next_steps",
    "ai_research_conclusion",
]


def _s(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6g}"
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, list):
        return "; ".join(_s(v) for v in value)
    return str(value)


def build_export_filename(run_id: UUID, run_date: date | None = None) -> str:
    d = run_date or datetime.now(timezone.utc).date()
    short = str(run_id).replace("-", "")[:8]
    return f"quant-lab-research-{d.isoformat()}-{short}.csv"


def _memory_meta(row: HypothesisRecord) -> dict[str, Any]:
    if row.memory_metadata:
        return dict(row.memory_metadata)
    payload = row.payload or {}
    meta = payload.get("memory_metadata")
    return dict(meta) if isinstance(meta, dict) else {}


async def rows_for_research_run(
    session: AsyncSession,
    run: ResearchRun,
) -> list[dict[str, str]]:
    hyp_rows = (
        await session.execute(
            select(HypothesisRecord)
            .where(HypothesisRecord.research_run_id == run.id)
            .options(
                selectinload(HypothesisRecord.backtest_result),
                selectinload(HypothesisRecord.evaluation),
                selectinload(HypothesisRecord.report),
            )
            .order_by(HypothesisRecord.created_at.asc())
        )
    ).scalars().all()

    opp_by_id: dict[str, ResearchOpportunityRecord] = {}
    opp_rows = (
        await session.execute(
            select(ResearchOpportunityRecord).where(
                ResearchOpportunityRecord.research_run_id == run.id
            )
        )
    ).scalars().all()
    for o in opp_rows:
        opp_by_id[str(o.id)] = o

    run_date = run.started_at.date() if run.started_at else ""
    rows: list[dict[str, str]] = []

    for h in hyp_rows:
        payload = h.payload or {}
        mem = _memory_meta(h)
        opp = None
        if h.opportunity_id is not None:
            opp = opp_by_id.get(str(h.opportunity_id))
        if opp is None and payload.get("source_opportunity_id"):
            opp = opp_by_id.get(str(payload["source_opportunity_id"]))

        universe = payload.get("asset_universe") or []
        symbol = (opp.symbol if opp else None) or (universe[0] if universe else "")

        bt: BacktestResultRecord | None = h.backtest_result
        metrics = (bt.metrics if bt else None) or {}
        ev: EvaluationRecord | None = h.evaluation
        ev_payload = (ev.payload if ev else None) or {}
        report: ReportRecord | None = h.report
        report_payload = (report.payload if report else None) or {}

        similar_ids = mem.get("similar_hypothesis_ids") or mem.get("duplicate_hypothesis_ids") or []
        dup_id = similar_ids[0] if similar_ids else mem.get("duplicate_hypothesis_id")

        if bt is not None:
            backtest_status = "COMPLETED"
        elif (h.pipeline_outcome or "") in {
            "INSUFFICIENT_DATA",
            "BACKTEST_FAILED",
            "RESEARCH_PLANNING_FAILED",
            "INVALID_HYPOTHESIS",
            "SKIPPED_DUPLICATE",
            "REJECTED_BEFORE_BACKTESTING",
        }:
            backtest_status = h.pipeline_outcome or ""
        else:
            backtest_status = ""

        classification = (
            (ev.status if ev else None)
            or payload.get("classification")
            or h.pipeline_outcome
            or ""
        )

        row = {
            "run_id": _s(run.id),
            "run_date": _s(run_date),
            "run_trigger": _s(run.trigger),
            "research_type": _s(
                payload.get("research_type")
                or (
                    "FOLLOW_UP"
                    if (h.parent_hypothesis_id or int(h.research_generation or 0) > 0)
                    else "NEW"
                )
            ),
            "research_thread_id": _s(payload.get("research_thread_id")),
            "hypothesis_id": _s(h.id),
            "parent_hypothesis_id": _s(h.parent_hypothesis_id or payload.get("parent_hypothesis_id")),
            "root_hypothesis_id": _s(
                h.root_hypothesis_id or payload.get("root_hypothesis_id") or h.id
            ),
            "research_generation": _s(
                h.research_generation
                if h.research_generation is not None
                else payload.get("research_generation", 0)
            ),
            "recommendation_id": _s(payload.get("recommendation_id")),
            "queue_item_id": _s(payload.get("queue_item_id")),
            "selection_reason": _s(payload.get("selection_reason")),
            "symbol": _s(symbol),
            "opportunity_score": _s(opp.opportunity_score if opp else None),
            "opportunity_priority": _s(opp.priority if opp else None),
            "source_anomalies": _s(payload.get("source_anomalies") or []),
            "hypothesis_title": _s(h.title),
            "hypothesis_statement": _s(payload.get("hypothesis_statement")),
            "ai_hypothesis_confidence": _s(h.confidence),
            "pipeline_outcome": _s(h.pipeline_outcome),
            "duplicate_similarity": _s(mem.get("similarity_score")),
            "duplicate_hypothesis_id": _s(dup_id),
            "backtest_status": _s(backtest_status),
            "validation_score": _s(
                ev.validation_score if ev else ev_payload.get("validation_score")
            ),
            "classification": _s(classification),
            "total_return": _s(metrics.get("total_return")),
            "cagr": _s(metrics.get("cagr")),
            "sharpe_ratio": _s(metrics.get("sharpe")),
            "sortino_ratio": _s(metrics.get("sortino")),
            "max_drawdown": _s(metrics.get("max_drawdown")),
            "win_rate": _s(metrics.get("win_rate")),
            "trade_count": _s(metrics.get("n_trades")),
            "average_trade_return": _s(metrics.get("average_trade_return")),
            "volatility": _s(metrics.get("volatility")),
            "benchmark_return": _s(metrics.get("benchmark_return")),
            "excess_return": _s(metrics.get("excess_return")),
            "critic_strengths": _s(ev_payload.get("strengths") or []),
            "critic_weaknesses": _s(ev_payload.get("weaknesses") or []),
            "risk_flags": _s(ev_payload.get("risk_flags") or []),
            "recommended_next_steps": _s(ev_payload.get("recommended_next_steps") or []),
            "ai_research_conclusion": _s(
                report_payload.get("final_assessment")
                or report_payload.get("classification_rationale")
                or h.pipeline_reason
            ),
        }
        rows.append(row)
    return rows


async def export_research_run_csv(
    session: AsyncSession,
    run_id: UUID,
    *,
    export_dir: Path | None = None,
) -> ResearchExport:
    """
    Write CSV for a research run and persist a ResearchExport row.

    Never raises to the caller for write failures — records FAILED status instead
    when possible. Re-raises only if the run itself is missing.
    """
    run = await session.get(ResearchRun, run_id)
    if run is None:
        raise ValueError(f"Research run {run_id} not found")

    settings = get_settings()
    out_dir = Path(export_dir) if export_dir is not None else settings.export_path
    run_date = run.started_at.date() if run.started_at else datetime.now(timezone.utc).date()
    file_name = build_export_filename(run.id, run_date)
    file_path = out_dir / file_name

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        rows = await rows_for_research_run(session, run)
        with file_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({col: row.get(col, "") for col in CSV_COLUMNS})

        export = ResearchExport(
            research_run_id=run.id,
            export_type="CSV",
            file_name=file_name,
            file_path=str(file_path),
            status="SUCCEEDED",
            error=None,
        )
        session.add(export)
        await session.flush()
        logger.info(
            "research_csv_exported",
            research_run_id=str(run.id),
            file_path=str(file_path),
            rows=len(rows),
        )
        return export
    except Exception as exc:  # noqa: BLE001 — export must not fail the research run
        logger.exception("research_csv_export_failed", research_run_id=str(run.id))
        export = ResearchExport(
            research_run_id=run.id,
            export_type="CSV",
            file_name=file_name,
            file_path=str(file_path),
            status="FAILED",
            error=str(exc),
        )
        session.add(export)
        await session.flush()
        return export
