"""CSV exporter for completed research runs — one row per hypothesis."""

from __future__ import annotations

import csv
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import ResearchExport, ResearchRun
from app.logging_config import get_logger

logger = get_logger(__name__)

CSV_COLUMNS: list[str] = [
    "run_id",
    "run_date",
    "run_trigger",
    "research_type",
    "research_thread_id",
    "research_thread_status",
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
    "opportunity_explanation",
    "triggering_signals",
    "source_anomalies",
    "hypothesis_title",
    "hypothesis_statement",
    "research_question",
    "ai_hypothesis_confidence",
    "expected_behavior",
    "holding_period",
    "pipeline_outcome",
    "duplicate_similarity",
    "duplicate_hypothesis_id",
    "duplicate_hypothesis_title",
    "metrics_source",
    "backtest_status",
    "experiment_design_summary",
    "entry_conditions",
    "exit_conditions",
    "historical_test_period",
    "benchmark",
    "transaction_cost_bps",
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
    "ai_learning",
    "followup_title",
    "followup_research_question",
    "followup_priority",
    "followup_status",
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


async def rows_for_research_run(
    session: AsyncSession,
    run: ResearchRun,
) -> list[dict[str, str]]:
    """Build CSV rows from the canonical report data (same source as PDF/brief)."""
    from app.services.exports.report_data import build_research_report_data

    data = await build_research_report_data(session, run.id, persist_recommendations=False)
    run_date = run.started_at.date() if run.started_at else ""
    learning_by_title = {
        L.hypothesis_title: L.statement for L in data.what_the_ai_learned
    }
    rows: list[dict[str, str]] = []

    for exp in data.experiments:
        period = ""
        if exp.backtest_start or exp.backtest_end:
            period = f"{exp.backtest_start or ''} to {exp.backtest_end or ''}".strip()
        m = exp.metrics
        rows.append(
            {
                "run_id": _s(run.id),
                "run_date": _s(run_date),
                "run_trigger": _s(run.trigger),
                "research_type": _s(exp.research_type),
                "research_thread_id": _s(exp.thread_id),
                "research_thread_status": _s(exp.thread_status),
                "hypothesis_id": _s(exp.hypothesis_id),
                "parent_hypothesis_id": _s(exp.parent_hypothesis_id),
                "root_hypothesis_id": _s(exp.root_hypothesis_id),
                "research_generation": _s(exp.research_generation),
                "recommendation_id": _s(exp.recommendation_id),
                "queue_item_id": _s(exp.queue_item_id),
                "selection_reason": _s(exp.selection_reason),
                "symbol": _s(exp.symbol),
                "opportunity_score": _s(exp.opportunity_score),
                "opportunity_priority": _s(exp.opportunity_priority),
                "opportunity_explanation": _s(exp.opportunity_summary),
                "triggering_signals": _s(exp.triggering_signals),
                "source_anomalies": _s(exp.source_anomalies),
                "hypothesis_title": _s(exp.title),
                "hypothesis_statement": _s(exp.hypothesis_statement),
                "research_question": _s(exp.research_question),
                "ai_hypothesis_confidence": _s(exp.ai_confidence),
                "expected_behavior": _s(exp.expected_behavior),
                "holding_period": _s(exp.holding_period),
                "pipeline_outcome": _s(exp.pipeline_outcome),
                "duplicate_similarity": _s(exp.duplicate_similarity),
                "duplicate_hypothesis_id": _s(exp.duplicate_hypothesis_id),
                "duplicate_hypothesis_title": _s(exp.memory_source_title),
                "metrics_source": _s(
                    "PRIOR_EXPERIMENT"
                    if exp.equity_from_memory
                    else ("THIS_RUN" if exp.reached_backtest else None)
                ),
                "backtest_status": _s(
                    "COMPLETED" if exp.reached_backtest else exp.pipeline_outcome
                ),
                "experiment_design_summary": _s(exp.experiment_design),
                "entry_conditions": _s(exp.entry_conditions),
                "exit_conditions": _s(exp.exit_conditions),
                "historical_test_period": _s(period),
                "benchmark": _s(exp.benchmark),
                "transaction_cost_bps": _s(exp.transaction_cost_bps),
                "validation_score": _s(exp.validation_score),
                "classification": _s(exp.classification),
                "total_return": _s(m.total_return if m else None),
                "cagr": _s(m.cagr if m else None),
                "sharpe_ratio": _s(m.sharpe if m else None),
                "sortino_ratio": _s(m.sortino if m else None),
                "max_drawdown": _s(m.max_drawdown if m else None),
                "win_rate": _s(m.win_rate if m else None),
                "trade_count": _s(m.n_trades if m else None),
                "average_trade_return": _s(m.average_trade_return if m else None),
                "volatility": _s(m.volatility if m else None),
                "benchmark_return": _s(m.benchmark_return if m else None),
                "excess_return": _s(m.excess_return if m else None),
                "critic_strengths": _s(exp.strengths),
                "critic_weaknesses": _s(exp.weaknesses),
                "risk_flags": _s(exp.risk_flags),
                "recommended_next_steps": _s(exp.recommended_next_steps),
                "ai_research_conclusion": _s(exp.final_assessment),
                "ai_learning": _s(learning_by_title.get(exp.title)),
                "followup_title": _s(exp.followup_title),
                "followup_research_question": _s(exp.followup_question),
                "followup_priority": _s(exp.followup_priority),
                "followup_status": _s(exp.followup_status),
            }
        )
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
