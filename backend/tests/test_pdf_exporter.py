"""Tests for PDF research report export and shared report data."""

from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import uuid4

from app.schemas.domain import (
    AutonomousResearchSummary,
    BriefOpportunity,
    EvaluationStatus,
    MarketObservation,
    OpportunityPriority,
    OpportunityResearchStatus,
    PerformanceMetrics,
    RecommendationStatus,
    RecommendedResearch,
    ResearchLearning,
    ResearchOpportunity,
    ResearchRunCounts,
    WhatHappensNext,
)
from app.services.exports.csv_exporter import CSV_COLUMNS
from app.services.exports.pdf_exporter import (
    OPPORTUNITY_SCORE_DISCLAIMER,
    build_pdf_filename,
    render_research_report_pdf,
)
from app.services.exports.report_data import ExperimentSection, ResearchReportData


def _metrics(**kwargs) -> PerformanceMetrics:
    base = dict(
        total_return=-0.1,
        cagr=-0.05,
        sharpe=0.02,
        sortino=0.01,
        max_drawdown=-0.4,
        win_rate=0.4,
        n_trades=40,
        average_trade_return=-0.01,
        volatility=0.3,
        benchmark_return=0.1,
        excess_return=-0.2,
    )
    base.update(kwargs)
    return PerformanceMetrics(**base)


def _sample_report_data(*, with_metrics: bool = True) -> ResearchReportData:
    run_id = uuid4()
    hyp_id = uuid4()
    opp = ResearchOpportunity(
        opportunity_id=uuid4(),
        symbol="TSLA",
        as_of=date(2026, 7, 22),
        opportunity_score=100,
        priority=OpportunityPriority.HIGH,
        signal_highlights=["1-day return: -13.87%"],
        supporting_metrics={"return_1d": -0.1387},
        summary="TSLA shock cluster",
        source_anomaly_types=[],
    )
    return ResearchReportData(
        research_run_id=run_id,
        trigger="MANUAL",
        state="COMPLETED",
        started_at=datetime(2026, 7, 23, 21, 0, tzinfo=timezone.utc),
        completed_at=datetime(2026, 7, 23, 21, 30, tzinfo=timezone.utc),
        headline="2 observations · 1 completed experiment",
        executive_summary=(
            "TSLA exhibited unusual post-shock conditions. Historical testing did not "
            "support short-term mean reversion under the tested rules."
        ),
        counts=ResearchRunCounts(
            assets_analyzed=30,
            anomalies_detected=25,
            opportunities_identified=18,
            hypotheses_generated=5,
            hypotheses_advanced_to_backtesting=2,
            strategies_backtested=2,
            rejected=2,
            duplicates_skipped=3,
        ),
        autonomous_research=AutonomousResearchSummary(
            new_assets_scanned=30,
            new_opportunities=18,
            new_hypotheses=5,
            new_experiments_completed=2,
            followups_considered=0,
            followups_completed=0,
            followups_deferred=0,
            followups_failed=0,
            summary="New market research completed; no follow-ups executed.",
        ),
        market_observations=[
            MarketObservation(
                opportunity_id=opp.opportunity_id,
                symbol="TSLA",
                statement="TSLA exhibited a cluster of unusual behavior.",
                research_opportunity_score=100,
                supporting_metrics={"return_1d": -0.1387},
                signal_highlights=["1-day return: -13.87%"],
            )
        ],
        brief_opportunities=[
            BriefOpportunity(
                opportunity=opp,
                research_status=OpportunityResearchStatus.HYPOTHESIS_REJECTED,
                hypotheses_generated=1,
                why_interesting="High information richness from multi-signal shock.",
            )
        ],
        experiments=[
            ExperimentSection(
                hypothesis_id=hyp_id,
                title="Post-shock mean reversion — TSLA",
                symbol="TSLA",
                asset_universe=["TSLA"],
                research_type="NEW",
                research_generation=0,
                ai_confidence=0.85,
                hypothesis_statement="After large negative shocks, TSLA mean-reverts.",
                rationale="Shock clustering",
                expected_behavior="partial recovery",
                holding_period=5,
                research_question="Does TSLA mean-revert after large shocks?",
                pipeline_outcome="REJECTED",
                reached_backtest=True,
                metrics=_metrics() if with_metrics else None,
                validation_score=35,
                classification="REJECTED",
                strengths=["Adequate sample size"],
                weaknesses=["Poor Sharpe"],
                risk_flags=["POOR_SHARPE"],
                recommended_next_steps=["Test momentum continuation"],
                final_assessment="The tested mean-reversion rules were not supported.",
                opportunity_score=100,
                backtest_start="2024-01-01",
                backtest_end="2026-07-01",
                entry_conditions=["RETURN_1D LT -0.05"],
                exit_conditions=["max holding period 5 days"],
                benchmark="SPY",
                transaction_cost_bps=5.0,
            ),
            ExperimentSection(
                hypothesis_id=uuid4(),
                title="Duplicate of prior TSLA idea",
                symbol="TSLA",
                asset_universe=["TSLA"],
                research_type="NEW",
                pipeline_outcome="SKIPPED_DUPLICATE",
                skipped_duplicate=True,
                duplicate_note=(
                    "Skipped because substantially similar research already exists "
                    "in Research Memory."
                ),
                duplicate_similarity=0.95,
                reached_backtest=False,
            ),
            ExperimentSection(
                hypothesis_id=uuid4(),
                title="Low-volume bounce — AMD",
                symbol="AMD",
                asset_universe=["AMD"],
                research_type="NEW",
                pipeline_outcome="INSUFFICIENT_EVIDENCE",
                reached_backtest=True,
                metrics=_metrics(n_trades=0, sharpe=0.0) if with_metrics else None,
                validation_score=10,
                classification="INSUFFICIENT_EVIDENCE",
                weaknesses=["Zero trades"],
                risk_flags=["ZERO_TRADES", "INSUFFICIENT_EVIDENCE"],
            ),
        ],
        what_the_ai_learned=[
            ResearchLearning(
                symbol="TSLA",
                hypothesis_title="Post-shock mean reversion — TSLA",
                classification=EvaluationStatus.REJECTED,
                statement=(
                    "Historical testing did not support short-term mean reversion "
                    "under the tested rules."
                ),
                grounded_metrics={"sharpe": 0.02},
            )
        ],
        duplicate_research_note=(
            "3 proposed hypotheses were not retested because substantially similar "
            "experiments already existed in Research Memory."
        ),
        recommendations=[
            RecommendedResearch(
                research_run_id=run_id,
                source_hypothesis_id=hyp_id,
                title="Test momentum continuation",
                research_question="Do TSLA-like shocks exhibit momentum continuation?",
                rationale="Prior mean reversion rejected",
                proposed_change="Invert expected behavior",
                priority=OpportunityPriority.HIGH,
                status=RecommendationStatus.PROPOSED,
            )
        ],
        what_happens_next=WhatHappensNext(
            proposed_count=1,
            queued_count=0,
            deferred_count=0,
            awaiting_results_count=0,
            highest_priority_title="Do TSLA-like shocks exhibit momentum continuation?",
            summary="1 follow-up experiment proposed · 0 queued",
        ),
        memory_skips=[
            {
                "hypothesis_title": "Duplicate of prior TSLA idea",
                "outcome": "SKIPPED_DUPLICATE",
                "previous_title": "Earlier TSLA study",
                "similarity_score": 0.95,
                "previous_classification": "REJECTED",
            }
        ],
    )


def _extract_pdf_content_text(pdf_bytes: bytes) -> str:
    """Best-effort extract of PDF content streams (handles FlateDecode)."""
    import re
    import zlib

    chunks: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.S):
        raw = match.group(1)
        try:
            raw = zlib.decompress(raw)
        except zlib.error:
            pass
        chunks.append(raw.decode("latin-1", errors="ignore"))
    return "\n".join(chunks)


def test_pdf_filename_format():
    rid = uuid4()
    name = build_pdf_filename(rid, date(2026, 7, 23))
    assert name.startswith("quant-lab-research-2026-07-23-")
    assert name.endswith(".pdf")


def test_render_pdf_for_completed_run_contains_key_sections():
    data = _sample_report_data()
    # Attach a tiny equity curve so the featured-experiment chart path runs.
    featured = next(e for e in data.experiments if e.reached_backtest and e.metrics)
    featured.equity_curve = [
        {"date": "2024-01-02", "equity": 1.0, "benchmark_equity": 1.0},
        {"date": "2024-02-01", "equity": 1.05, "benchmark_equity": 1.02},
        {"date": "2024-03-01", "equity": 0.95, "benchmark_equity": 1.04},
        {"date": "2024-04-01", "equity": 0.98, "benchmark_equity": 1.06},
        {"date": "2024-05-01", "equity": 1.10, "benchmark_equity": 1.08},
        {"date": "2024-06-01", "equity": 1.12, "benchmark_equity": 1.09},
    ]
    pdf_bytes = render_research_report_pdf(data)
    assert pdf_bytes.startswith(b"%PDF")
    assert len(pdf_bytes) > 1500
    text = _extract_pdf_content_text(pdf_bytes)
    assert "QUANT LAB" in text
    assert "EXECUTIVE SUMMARY" in text
    assert "FEATURED EXPERIMENT" in text
    assert "WHAT THE AI LEARNED" in text
    assert "RECOMMENDED NEXT" in text
    assert "mean reversion" in text.lower()
    # Chart is embedded as an image (PNG stream), not as text labels.
    assert b"/Image" in pdf_bytes or b"Image" in pdf_bytes


def test_equity_chart_png_renders_peak_and_drawdown():
    from app.services.exports.equity_chart import render_equity_chart_png

    curve = []
    eq = 1.0
    for i in range(40):
        if i < 10:
            eq *= 1.01
        elif i < 25:
            eq *= 0.985
        else:
            eq *= 1.008
        curve.append(
            {
                "date": f"2024-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}",
                "equity": eq,
                "benchmark_equity": 1.0 + i * 0.002,
            }
        )
    png = render_equity_chart_png(curve, title="Equity vs benchmark")
    assert png is not None
    assert png.startswith(b"\x89PNG")
    assert len(png) > 2000


def test_pdf_handles_missing_metrics():
    data = _sample_report_data(with_metrics=False)
    pdf_bytes = render_research_report_pdf(data)
    assert pdf_bytes.startswith(b"%PDF")
    assert len(pdf_bytes) > 1000
    text = _extract_pdf_content_text(pdf_bytes)
    assert "Metrics unavailable" in text or "FEATURED EXPERIMENT" in text


def test_pdf_prefers_one_page_for_typical_brief():
    data = _sample_report_data()
    pdf_bytes = render_research_report_pdf(data)
    # fpdf2 emits /Count N early in the Pages object.
    import re

    m = re.search(rb"/Count\s+(\d+)", pdf_bytes)
    assert m is not None
    assert int(m.group(1)) == 1


def test_pdf_includes_opportunity_score_disclaimer_concept():
    assert "does not represent expected return" in OPPORTUNITY_SCORE_DISCLAIMER.lower()


def test_csv_includes_new_structured_fields():
    for col in (
        "research_question",
        "experiment_design_summary",
        "entry_conditions",
        "exit_conditions",
        "historical_test_period",
        "benchmark",
        "transaction_cost_bps",
        "opportunity_explanation",
        "followup_title",
        "followup_research_question",
        "followup_priority",
        "followup_status",
        "ai_learning",
        "research_thread_status",
    ):
        assert col in CSV_COLUMNS


def test_report_data_experiments_distinguish_skipped_and_insufficient():
    data = _sample_report_data()
    outcomes = {e.pipeline_outcome for e in data.experiments}
    assert "SKIPPED_DUPLICATE" in outcomes
    assert "INSUFFICIENT_EVIDENCE" in outcomes
    assert "REJECTED" in outcomes
    skipped = next(e for e in data.experiments if e.skipped_duplicate)
    assert "similar research" in (skipped.duplicate_note or "").lower()
