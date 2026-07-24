"""PDF exporter — institutional-style AI Quant Research Report."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from fpdf import FPDF
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import ResearchExport, ResearchRun
from app.logging_config import get_logger
from app.services.exports.report_data import ResearchReportData, build_research_report_data

logger = get_logger(__name__)

OPPORTUNITY_SCORE_DISCLAIMER = (
    "Research Opportunity Score represents research priority based on unusual market "
    "conditions. It does not represent expected return, investment quality, or "
    "probability of strategy success."
)


def build_pdf_filename(run_id: UUID, run_date: date | None = None) -> str:
    d = run_date or datetime.now(timezone.utc).date()
    short = str(run_id).replace("-", "")[:8]
    return f"quant-lab-research-{d.isoformat()}-{short}.pdf"


def _safe(text: Any) -> str:
    """FPDF core fonts are Latin-1; normalize common unicode punctuation."""
    if text is None:
        return ""
    s = str(text)
    replacements = {
        "\u2014": "-",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2026": "...",
        "\u00a0": " ",
        "\u2193": "->",
        "\u2192": "->",
        "\u2260": "!=",
    }
    for a, b in replacements.items():
        s = s.replace(a, b)
    return s.encode("latin-1", errors="replace").decode("latin-1")


def _pct(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:.1%}"


def _num(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "-"
    return f"{value:.{digits}f}"


class ResearchReportPDF(FPDF):
    def __init__(self, run_date: str) -> None:
        super().__init__(orientation="P", unit="mm", format="A4")
        self.run_date = run_date
        self.set_auto_page_break(auto=True, margin=18)
        self.set_margins(16, 16, 16)

    def header(self) -> None:
        if self.page_no() == 1:
            return
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(100, 100, 100)
        half = self.epw / 2
        self.cell(half, 6, _safe("Quant Lab  |  AI Quant Research Report"), align="L")
        self.cell(half, 6, _safe(self.run_date), align="R", new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(200, 200, 200)
        self.line(16, self.get_y(), 194, self.get_y())
        self.ln(4)

    def footer(self) -> None:
        self.set_y(-14)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(120, 120, 120)
        self.cell(0, 8, f"Page {self.page_no()}/{{nb}}", align="C")

    def section_title(self, title: str) -> None:
        self.ln(3)
        if self.get_y() > 250:
            self.add_page()
        self.set_font("Helvetica", "B", 13)
        self.set_text_color(20, 20, 20)
        self.cell(0, 8, _safe(title), new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(40, 40, 40)
        self.line(16, self.get_y(), 80, self.get_y())
        self.ln(3)

    def subsection(self, title: str) -> None:
        if self.get_y() > 255:
            self.add_page()
        self.set_font("Helvetica", "B", 10)
        self.set_text_color(30, 30, 30)
        self.cell(0, 7, _safe(title), new_x="LMARGIN", new_y="NEXT")

    def body(self, text: str, *, size: int = 9) -> None:
        self.set_x(self.l_margin)
        self.set_font("Helvetica", "", size)
        self.set_text_color(40, 40, 40)
        self.multi_cell(0, 5, _safe(text), new_x="LMARGIN", new_y="NEXT")
        self.ln(1)

    def muted(self, text: str) -> None:
        self.set_x(self.l_margin)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(110, 110, 110)
        self.multi_cell(0, 4.5, _safe(text), new_x="LMARGIN", new_y="NEXT")
        self.ln(1)

    def kv(self, label: str, value: str) -> None:
        self.set_x(self.l_margin)
        label_w = 48
        self.set_font("Helvetica", "B", 8)
        self.set_text_color(80, 80, 80)
        self.cell(label_w, 5, _safe(label))
        self.set_font("Helvetica", "", 8)
        self.set_text_color(30, 30, 30)
        self.multi_cell(
            self.epw - label_w,
            5,
            _safe(value) or "-",
            new_x="LMARGIN",
            new_y="NEXT",
        )

    def bullet(self, text: str) -> None:
        self.set_x(self.l_margin)
        self.set_font("Helvetica", "", 9)
        self.set_text_color(40, 40, 40)
        self.multi_cell(0, 5, _safe(f"- {text}"), new_x="LMARGIN", new_y="NEXT")


def render_research_report_pdf(data: ResearchReportData) -> bytes:
    """Render ResearchReportData to PDF bytes (no I/O)."""
    run_date = (
        data.started_at.date().isoformat()
        if data.started_at
        else datetime.now(timezone.utc).date().isoformat()
    )
    pdf = ResearchReportPDF(run_date=run_date)
    pdf.alias_nb_pages()
    pdf.add_page()

    # Cover / title
    pdf.set_font("Helvetica", "B", 22)
    pdf.set_text_color(15, 15, 15)
    pdf.cell(0, 12, "QUANT LAB", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 14)
    pdf.set_text_color(60, 60, 60)
    pdf.cell(0, 8, "AI QUANT RESEARCH REPORT", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_draw_color(30, 30, 30)
    pdf.line(16, pdf.get_y(), 194, pdf.get_y())
    pdf.ln(6)

    pdf.kv("Run Date", run_date)
    pdf.kv("Research Run ID", str(data.research_run_id))
    pdf.kv("Trigger", data.trigger)
    pdf.kv("Run Status", data.state)
    pdf.kv(
        "Start Time",
        data.started_at.isoformat() if data.started_at else "-",
    )
    pdf.kv(
        "Completion Time",
        data.completed_at.isoformat() if data.completed_at else "-",
    )

    # Executive summary
    pdf.section_title("EXECUTIVE SUMMARY")
    pdf.body(data.executive_summary or data.headline or "No executive summary available.")
    if data.autonomous_research and data.autonomous_research.summary:
        pdf.muted(data.autonomous_research.summary)

    # Run summary
    pdf.section_title("RUN SUMMARY")
    c = data.counts
    stats = [
        ("Assets scanned", c.assets_analyzed),
        ("Raw anomalies detected", c.anomalies_detected),
        ("Research opportunities identified", c.opportunities_identified),
        ("Hypotheses generated", c.hypotheses_generated),
        ("Hypotheses advanced to backtesting", c.hypotheses_advanced_to_backtesting),
        ("Backtests completed", c.strategies_backtested),
        ("Promising", c.promising),
        ("Needs more research", c.needs_more_research),
        ("Rejected", c.rejected),
        ("Insufficient evidence", c.insufficient_evidence),
        ("Invalid hypotheses", c.invalid_hypotheses),
        ("Duplicates skipped", c.duplicates_skipped),
    ]
    if data.autonomous_research:
        stats.append(
            ("Follow-up experiments completed", data.autonomous_research.followups_completed)
        )
    for label, value in stats:
        pdf.kv(label, str(value))

    # Market observations
    pdf.section_title("TODAY'S MARKET OBSERVATIONS")
    if not data.market_observations:
        pdf.muted("No synthesized market observations for this run.")
    for obs in data.market_observations:
        pdf.subsection(f"{obs.symbol}  |  Research Opportunity Score {obs.research_opportunity_score}/100")
        pdf.body(obs.statement)
        if obs.signal_highlights:
            pdf.muted("; ".join(obs.signal_highlights[:6]))

    # Opportunities
    pdf.section_title("TOP RESEARCH OPPORTUNITIES")
    pdf.muted(OPPORTUNITY_SCORE_DISCLAIMER)
    if not data.brief_opportunities:
        pdf.muted("No research opportunities identified.")
    for brief_opp in data.brief_opportunities[:8]:
        opp = brief_opp.opportunity
        pdf.subsection(
            f"{opp.symbol}  |  Score {opp.opportunity_score}/100  |  {opp.priority.value}  |  {brief_opp.research_status.value}"
        )
        pdf.body(brief_opp.why_interesting or opp.summary)
        if opp.signal_highlights:
            pdf.muted("Signals: " + "; ".join(opp.signal_highlights[:5]))
        pdf.muted(f"Hypotheses generated from this opportunity: {brief_opp.hypotheses_generated}")

    # Hypotheses investigated
    pdf.section_title("HYPOTHESES INVESTIGATED")
    for exp in data.experiments:
        pdf.subsection(exp.title)
        pdf.kv("Symbol / Universe", ", ".join(exp.asset_universe) or (exp.symbol or "-"))
        pdf.kv("Research Type", exp.research_type)
        if exp.ai_confidence is not None:
            pdf.kv("AI Hypothesis Confidence", f"{round(exp.ai_confidence * 100)}/100")
        if exp.hypothesis_statement:
            pdf.body(exp.hypothesis_statement)
        if exp.rationale:
            pdf.muted(f"Rationale: {exp.rationale}")
        if exp.expected_behavior:
            pdf.muted(f"Expected behavior: {exp.expected_behavior}")
        if exp.holding_period:
            pdf.kv("Holding Period", f"{exp.holding_period} trading days")
        pdf.kv("Pipeline Outcome", exp.pipeline_outcome or "-")
        if exp.skipped_duplicate:
            pdf.body(exp.duplicate_note or "Skipped because substantially similar research already exists.")
            if exp.duplicate_similarity is not None:
                pdf.muted(f"Similarity score: {exp.duplicate_similarity:.2f}")
        elif exp.pipeline_reason:
            pdf.muted(exp.pipeline_reason)

    # Completed experiments
    completed = [e for e in data.experiments if e.reached_backtest]
    pdf.section_title("COMPLETED EXPERIMENTS")
    if not completed:
        pdf.muted("No hypotheses reached backtesting in this run.")
    for exp in completed:
        if pdf.get_y() > 220:
            pdf.add_page()
        pdf.subsection(exp.title)
        if exp.research_question:
            pdf.kv("Research Question", exp.research_question)
        if exp.why_investigated:
            pdf.body(f"Why investigated: {exp.why_investigated}")
        if exp.hypothesis_statement:
            pdf.body(f"Hypothesis: {exp.hypothesis_statement}")

        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(0, 6, "Experiment Design", new_x="LMARGIN", new_y="NEXT")
        pdf.kv("Asset universe", ", ".join(exp.asset_universe) or "-")
        pdf.kv(
            "Historical period",
            f"{exp.backtest_start or '-'} to {exp.backtest_end or '-'}",
        )
        pdf.kv("Entry conditions", "; ".join(exp.entry_conditions) or "-")
        pdf.kv("Exit conditions", "; ".join(exp.exit_conditions) or "-")
        pdf.kv("Holding period", str(exp.holding_period or "-"))
        pdf.kv("Benchmark", exp.benchmark or "-")
        pdf.kv(
            "Transaction costs",
            f"{exp.transaction_cost_bps} bps" if exp.transaction_cost_bps is not None else "-",
        )
        pdf.kv("Validation method", exp.validation_method or "-")

        m = exp.metrics
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(0, 6, "Backtest Results", new_x="LMARGIN", new_y="NEXT")
        if m:
            pdf.kv("Total return", _pct(m.total_return))
            pdf.kv("CAGR", _pct(m.cagr))
            pdf.kv("Sharpe ratio", _num(m.sharpe))
            pdf.kv("Sortino ratio", _num(m.sortino))
            pdf.kv("Maximum drawdown", _pct(m.max_drawdown))
            pdf.kv("Win rate", _pct(m.win_rate))
            pdf.kv("Trade count", str(m.n_trades))
            pdf.kv("Average trade return", _pct(m.average_trade_return))
            pdf.kv("Volatility", _pct(m.volatility))
            pdf.kv("Benchmark return", _pct(m.benchmark_return))
            pdf.kv("Excess return", _pct(m.excess_return))
        else:
            pdf.muted("Metrics unavailable.")

        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(0, 6, "Critic Assessment", new_x="LMARGIN", new_y="NEXT")
        if exp.ai_confidence is not None:
            pdf.kv("AI Hypothesis Confidence", f"{round(exp.ai_confidence * 100)}/100")
        pdf.kv(
            "Empirical Validation Score",
            f"{exp.validation_score}/100" if exp.validation_score is not None else "-",
        )
        pdf.kv("Final Classification", exp.classification or "-")
        if exp.strengths:
            pdf.muted("Strengths: " + "; ".join(exp.strengths))
        if exp.weaknesses:
            pdf.muted("Weaknesses: " + "; ".join(exp.weaknesses))
        if exp.risk_flags:
            pdf.muted("Risk flags: " + "; ".join(exp.risk_flags))
        if exp.recommended_next_steps:
            pdf.muted("Recommended next steps: " + "; ".join(exp.recommended_next_steps))
        if exp.final_assessment:
            pdf.set_font("Helvetica", "B", 9)
            pdf.cell(0, 6, "AI Research Conclusion", new_x="LMARGIN", new_y="NEXT")
            pdf.body(exp.final_assessment)

    # What the AI learned
    pdf.section_title("WHAT THE AI LEARNED")
    if not data.what_the_ai_learned:
        pdf.muted("No completed-experiment learnings available.")
    for learning in data.what_the_ai_learned:
        label = learning.symbol or learning.hypothesis_title
        cls = learning.classification.value if learning.classification else ""
        pdf.subsection(f"{label}  {cls}".strip())
        pdf.body(learning.statement)
    if data.duplicate_research_note:
        pdf.muted(data.duplicate_research_note)

    # Recommended next research
    pdf.section_title("RECOMMENDED NEXT RESEARCH")
    if not data.recommendations:
        pdf.muted("No follow-up recommendations were generated.")
    for rec in data.recommendations:
        pdf.subsection(f"{rec.title}  [{rec.status.value}]  Priority {rec.priority.value}")
        pdf.body(rec.research_question)
        pdf.muted(f"Rationale: {rec.rationale}")
        pdf.muted(f"Proposed change: {rec.proposed_change}")
        if rec.selection_reason:
            pdf.muted(f"Selection: {rec.selection_reason}")

    # Research lineage
    pdf.section_title("RESEARCH LINEAGE")
    if data.learning_loops:
        for loop in data.learning_loops:
            pdf.subsection(
                f"{loop.symbol}  |  Research Opportunity Score {loop.research_opportunity_score}/100"
            )
            for step in loop.steps:
                pdf.bullet(f"{step.kind.upper()}: {step.title}" + (f" — {step.detail}" if step.detail else ""))
    elif data.threads:
        for thread in data.threads:
            pdf.subsection(f"{thread.symbol or 'Thread'} — {thread.title}")
            pdf.kv("Status", thread.status.value)
            pdf.kv("Experiments", str(thread.experiment_count))
            pdf.kv("Current generation", str(thread.current_generation))
            if thread.latest_classification:
                pdf.kv(
                    "Latest classification",
                    thread.latest_classification.value
                    if hasattr(thread.latest_classification, "value")
                    else str(thread.latest_classification),
                )
            if thread.next_queued_title:
                pdf.muted(f"Next queued: {thread.next_queued_title}")
    else:
        # Fall back to generation chain from experiments
        by_root: dict[str, list] = {}
        for exp in data.experiments:
            # group by symbol + root via generation order
            key = exp.symbol or exp.title
            by_root.setdefault(key, []).append(exp)
        wrote = False
        for key, exps in by_root.items():
            chained = sorted(exps, key=lambda e: e.research_generation)
            if len(chained) < 2 and not any(e.research_type == "FOLLOW_UP" for e in chained):
                continue
            wrote = True
            pdf.subsection(str(key))
            for exp in chained:
                pdf.bullet(
                    f"Generation {exp.research_generation}: {exp.title} -> {exp.pipeline_outcome or exp.classification or '-'}"
                )
        if not wrote:
            pdf.muted("No multi-generation research threads for this run.")

    # Research memory
    pdf.section_title("RESEARCH MEMORY ACTIVITY")
    if data.duplicate_research_note:
        pdf.body(data.duplicate_research_note)
    if data.memory_skips:
        for skip in data.memory_skips:
            pdf.bullet(
                f"{skip.get('hypothesis_title')}: skipped"
                + (
                    f" (similar to prior '{skip.get('previous_title')}')"
                    if skip.get("previous_title")
                    else ""
                )
                + (
                    f"; similarity {skip.get('similarity_score'):.2f}"
                    if isinstance(skip.get("similarity_score"), (int, float))
                    else ""
                )
                + (
                    f"; prior classification {skip.get('previous_classification')}"
                    if skip.get("previous_classification")
                    else ""
                )
            )
    elif not data.duplicate_research_note:
        pdf.muted("No duplicate research skips recorded for this run.")

    # What happens next
    pdf.section_title("WHAT HAPPENS NEXT?")
    if data.what_happens_next:
        pdf.body(data.what_happens_next.summary)
        pdf.kv("Proposed", str(data.what_happens_next.proposed_count))
        pdf.kv("Queued", str(data.what_happens_next.queued_count))
        pdf.kv("Deferred", str(data.what_happens_next.deferred_count or 0))
        pdf.kv("Awaiting results", str(data.what_happens_next.awaiting_results_count))
        if data.what_happens_next.highest_priority_title:
            pdf.muted(
                "Highest-priority next experiment: "
                + data.what_happens_next.highest_priority_title
            )
    else:
        pdf.muted("No follow-up queue summary available.")

    # Methodology
    pdf.section_title("METHODOLOGY & DISCLAIMER")
    pdf.body(
        "Quant Lab uses AI agents to observe markets, form testable hypotheses, and "
        "prioritize research. Quantitative calculations, feature engineering, and "
        "backtests are deterministic and reproducible from persisted inputs. "
        "Historical results do not guarantee future performance. "
        "Research Opportunity Score is a measure of unusualness and information "
        "richness for research prioritization — not an investment score, expected "
        "return, or probability of strategy success. "
        "This report is for quantitative research purposes only. "
        "The system does not execute trades, place orders, or generate buy/sell signals."
    )

    out = pdf.output()
    if isinstance(out, (bytes, bytearray)):
        return bytes(out)
    return str(out).encode("latin-1", errors="replace")


async def export_research_run_pdf(
    session: AsyncSession,
    run_id: UUID,
    *,
    export_dir: Path | None = None,
) -> ResearchExport:
    """Write PDF for a research run and persist a ResearchExport row."""
    run = await session.get(ResearchRun, run_id)
    if run is None:
        raise ValueError(f"Research run {run_id} not found")

    settings = get_settings()
    out_dir = Path(export_dir) if export_dir is not None else settings.export_path
    run_date = run.started_at.date() if run.started_at else datetime.now(timezone.utc).date()
    file_name = build_pdf_filename(run.id, run_date)
    file_path = out_dir / file_name

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        data = await build_research_report_data(
            session, run_id, persist_recommendations=False
        )
        pdf_bytes = render_research_report_pdf(data)
        file_path.write_bytes(pdf_bytes)

        export = ResearchExport(
            research_run_id=run.id,
            export_type="PDF",
            file_name=file_name,
            file_path=str(file_path),
            status="SUCCEEDED",
            error=None,
        )
        session.add(export)
        await session.flush()
        logger.info(
            "research_pdf_exported",
            research_run_id=str(run.id),
            file_path=str(file_path),
            bytes=len(pdf_bytes),
        )
        return export
    except Exception as exc:  # noqa: BLE001
        logger.exception("research_pdf_export_failed", research_run_id=str(run.id))
        export = ResearchExport(
            research_run_id=run.id,
            export_type="PDF",
            file_name=file_name,
            file_path=str(file_path),
            status="FAILED",
            error=str(exc),
        )
        session.add(export)
        await session.flush()
        return export
